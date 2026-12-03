#!/usr/bin/env python3
"""Fetch the study-only and copyleft sets from their original sources, on this computer, and index them locally.

    python3 fetch_study.py --accept-licence [--library ~/FORM-library] [--sets cad_recode,gencad_code,...] [--no-index]

These sets are not redistributed by form-library: their licences are non-commercial, share-alike, copyleft or not
stated. This script downloads each one from its own publisher into <library>/raw/, so the copy on your machine comes
to you under the publisher's terms. It prints every licence before anything is downloaded and needs --accept-licence.

Downloads resume where they stopped. Nothing downloaded is executed: code files are read as text by the indexer.
After the downloads it rebuilds the index (scripts/build_index.py) in a Python environment of its own
(<library>/.venv, made with uv when it is installed, else with venv and pip).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.request
from pathlib import Path

BANNED = re.compile(r"earthtojake|texttocad|text-to-cad\.studio", re.I)
PINS = ["numpy==2.5.5", "pyarrow==26.0.1", "model2vec==0.11.0", "huggingface_hub==2.5.0", "py7zr==0.22.0"]

SETS = {
    "copyleft_libs": dict(
        name="NopSCADlib and MCAD (OpenSCAD libraries)", licence="GPL-3.0 (NopSCADlib), LGPL-2.1 (MCAD)",
        url="https://github.com/nophead/NopSCADlib, https://github.com/openscad/MCAD", size="about 75 MB"),
    "github_repos": dict(
        name="Copyleft and study-only GitHub repositories (list in research/gh_pick.json)",
        licence="per repository: GPL, LGPL, AGPL, CC-BY-SA, CERN-OHL, EUPL, EPL, or no licence (all rights reserved)",
        url="https://github.com", size="about 200 MB (code files, licences and READMEs only)"),
    "cad_recode": dict(
        name="CAD-Recode v1.5 (20 train batches + val)", licence="CC-BY-NC-4.0 (non-commercial)",
        url="https://huggingface.co/datasets/filapro/cad-recode-v1.5", size="about 0.95 GB (197,000 small files, one git clone)"),
    "gencad_code": dict(
        name="GenCAD-Code", licence="none stated; DeepCAD/Onshape derived",
        url="https://huggingface.co/datasets/CADCODER/GenCAD-Code", size="about 725 MB"),
    "text2cadquery": dict(
        name="Text-to-CadQuery", licence="none stated; derived from Text2CAD (CC-BY-NC-SA-4.0)",
        url="https://huggingface.co/datasets/ricemonster/Text-to-CadQuery", size="about 64 MB",
        get="https://huggingface.co/datasets/ricemonster/Text-to-CadQuery/resolve/main/CadQuery.zip"),
    "deepcad": dict(
        name="DeepCAD JSON sequences", licence="code MIT; data has no licence statement (Onshape public documents)",
        url="http://www.cs.columbia.edu/cg/deepcad/data.tar", size="about 208 MB"),
    "f360_joint": dict(
        name="Fusion 360 Gallery joint dataset (summarised; bodies dropped)",
        licence="Fusion 360 Gallery Dataset License: non-commercial research only",
        url="https://github.com/AutodeskAILab/Fusion360GalleryDataset", size="2.98 GB download, about 30 MB kept"),
}
COPYLEFT_LIBS = ("nophead/NopSCADlib", "openscad/MCAD")


def say(s: str) -> None:
    print(s, flush=True)


class DownloadFailed(OSError):
    """A download that did not finish: the source is gone (404, 410), refused, or kept failing."""


def download(url: str, dest: Path, tries: int = 4) -> Path:
    """Resumable HTTP download to dest (a .part file until complete). A source that is gone or refused (4xx other
    than 408 and 429) is not retried. Raises DownloadFailed."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        return dest
    part = dest.with_name(dest.name + ".part")
    for attempt in range(tries):
        have = part.stat().st_size if part.exists() else 0
        req = urllib.request.Request(url, headers={"User-Agent": "form-library-fetch", **({"Range": f"bytes={have}-"} if have else {})})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:          # noqa: S310 (fixed publisher URLs)
                if have and r.status != 206:
                    have = 0
                total = have + int(r.headers.get("Content-Length") or 0)
                shown = -1
                with open(part, "ab" if have else "wb") as f:
                    while True:
                        b = r.read(1 << 20)
                        if not b:
                            break
                        f.write(b)
                        have += len(b)
                        pct = int(100 * have / total) if total else -1
                        if pct != shown and pct % 5 == 0:
                            say(f"{dest.name}: {have / 1e6:.0f} MB ({pct}%)")
                            shown = pct
            part.replace(dest)
            return dest
        except urllib.error.HTTPError as e:
            if 400 <= e.code < 500 and e.code not in (408, 429):
                raise DownloadFailed(f"could not download {url}: HTTP {e.code} {e.reason}") from None
            say(f"{dest.name}: {e}; retrying ({attempt + 1}/{tries})")
            time.sleep(3 * (attempt + 1))
        except OSError as e:
            say(f"{dest.name}: {e}; retrying ({attempt + 1}/{tries})")
            time.sleep(3 * (attempt + 1))
    raise DownloadFailed(f"could not download {url}")


WIN_BAD = re.compile(r'[<>:"|?*\\\x00-\x1f]')
WIN_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def win_safe(rel: str) -> str:
    """The path with every part valid on Windows (the same rule as scripts/build_pack.py): <>:"|?* and control
    characters become "-", no trailing dot or space, a reserved device name gets a leading "_"."""
    out = []
    for part in rel.replace("\\", "/").split("/"):
        q = WIN_BAD.sub("-", part).rstrip(" .") or "-"
        if q.split(".")[0].upper() in WIN_RESERVED:
            q = "_" + q
        out.append(q)
    return "/".join(out)


def safe_name(rel: str) -> str:
    return win_safe(rel) if os.name == "nt" else rel


def github_zip(repo: str, dest: Path, patterns: tuple) -> None:
    """Windows: the repository as one zip download, unpacked with names Windows accepts (a git checkout stops at the
    first name it cannot create). Keeps only the files the patterns name, like the sparse checkout does."""
    import fnmatch, zipfile
    f = download(f"https://codeload.github.com/{repo}/zip/HEAD", dest.parent / ".download" / (dest.name + ".zip"))
    root = dest.resolve()
    with zipfile.ZipFile(f) as z:
        for m in z.infolist():
            if m.is_dir():
                continue
            rel = m.filename.split("/", 1)[1] if "/" in m.filename else m.filename   # drop "<repo>-<sha>/"
            top = "/" + rel
            if not any(fnmatch.fnmatch(rel.rsplit("/", 1)[-1], p) if not p.startswith("/") else fnmatch.fnmatch(top, p)
                       for p in patterns):
                continue
            t = (root / win_safe(rel)).resolve()
            if root not in t.parents:
                continue                                  # no absolute paths, no ".."
            t.parent.mkdir(parents=True, exist_ok=True)
            with z.open(m) as src, open(t, "wb") as out:
                shutil.copyfileobj(src, out)
    f.unlink(missing_ok=True)


def git_sparse(repo: str, dest: Path) -> None:
    if dest.exists():
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    patterns = ("*.py", "*.scad", "*.FCMacro", "/LICENSE*", "/LICENCE*", "/COPYING*", "/README*")
    try:
        if os.name == "nt":
            github_zip(repo, dest, patterns)
            return
        subprocess.run(["git", "clone", "-q", "--depth", "1", "--filter=blob:none", "--sparse",
                        f"https://github.com/{repo}", str(dest)], check=True, timeout=300,
                       env=dict(os.environ, GIT_TERMINAL_PROMPT="0"))     # a removed repository fails, never asks
        subprocess.run(["git", "sparse-checkout", "set", "--no-cone", *patterns], cwd=dest, check=True, timeout=300)
        shutil.rmtree(dest / ".git", ignore_errors=True)
    except (subprocess.SubprocessError, OSError) as e:
        shutil.rmtree(dest, ignore_errors=True)
        say(f"skipped {repo}: {e}")


PACK_TAG = "v1.0.3"
PACK_PARTS = ("code.tar.gz", "step.tar.gz", "automate.tar")
PACK_URL = "https://github.com/kaizensx/form-library/releases/download/{tag}/{name}"


def ensure_pack(L: Path) -> None:
    """The index is rebuilt from the files on disk, so every redistributable part must be there first, or its rows
    would be lost. Downloads only the parts that are missing, checks each SHA-256 before unpacking."""
    have = {"code.tar.gz": (L / "raw" / "ship").is_dir() and any((L / "raw" / "ship").glob("*")),
            "step.tar.gz": (L / "raw" / "ship" / "FreeCAD__FreeCAD-library").is_dir(),
            "automate.tar": (L / "raw" / "ship" / "automate" / "assemblies.parquet").exists()}
    missing = [n for n in PACK_PARTS if not have[n]]
    if not missing:
        return
    import hashlib
    dl = L / ".download"
    sums = {}
    for line in download(PACK_URL.format(tag=PACK_TAG, name="SHA256SUMS"), dl / "SHA256SUMS").read_text().splitlines():
        h, _, n = line.strip().partition("  ")
        sums[n.lstrip("*")] = h
    for part in missing:
        name = f"form-library-{PACK_TAG[1:]}-{part}"
        say(f"Installing the missing pack part {name} (its rows would be lost from the index otherwise)...")
        f = download(PACK_URL.format(tag=PACK_TAG, name=name), dl / name)
        h = hashlib.sha256()
        with open(f, "rb") as fh:
            for b in iter(lambda: fh.read(1 << 20), b""):
                h.update(b)
        if sums.get(name) != h.hexdigest():
            f.unlink(missing_ok=True)
            raise SystemExit(f"{name}: SHA-256 does not match SHA256SUMS; nothing unpacked")
        with tarfile.open(f) as tf:
            root = L.resolve()
            for m in tf.getmembers():                     # no absolute paths, no "..", no links out of the library
                m.name = safe_name(m.name)                # names Windows refuses are renamed, never a failure
                m.pax_headers = {k: v for k, v in m.pax_headers.items() if k not in ("path", "linkpath")}
                t = (root / m.name).resolve()
                if not (m.isfile() or m.isdir()) or (t != root and root not in t.parents):
                    raise SystemExit(f"{name}: unsafe member {m.name!r}; nothing more unpacked")
            if hasattr(tarfile, "data_filter"):
                tf.extractall(root, filter="data")
            else:
                tf.extractall(root)                       # noqa: S202 (members checked above)
        f.unlink()
    shutil.rmtree(dl, ignore_errors=True)


def hf_git(repo: str, dest: Path, *paths: str) -> None:
    """A dataset of many small files: one shallow sparse git clone (a few packs, about a minute)
    instead of one HTTP request per file, which the host rate-limits to hours."""
    if dest.exists() and any(dest.rglob("*.py")):
        return
    shutil.rmtree(dest, ignore_errors=True)
    dest.parent.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, GIT_LFS_SKIP_SMUDGE="1")
    try:
        subprocess.run(["git", "-c", "core.longpaths=true", "clone", "-q", "--depth", "1", "--filter=blob:none", "--sparse",
                        f"https://huggingface.co/datasets/{repo}", str(dest)], check=True, timeout=1800, env=env)
        subprocess.run(["git", "sparse-checkout", "set", "--no-cone", *paths], cwd=dest, check=True,
                       timeout=1800, env=env)
    except (subprocess.SubprocessError, OSError) as e:
        shutil.rmtree(dest, ignore_errors=True)
        raise SystemExit(f"could not fetch {repo}: {e}")
    shutil.rmtree(dest / ".git", ignore_errors=True)


def venv_python(L: Path) -> Path:
    py = L / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if py.exists():
        return py
    uv = shutil.which("uv")
    if uv:
        subprocess.run([uv, "venv", "-q", "--python", "3.12", str(L / ".venv")], check=True)
        subprocess.run([uv, "pip", "install", "-q", "--python", str(py), *PINS], check=True)
    else:
        subprocess.run([sys.executable, "-m", "venv", str(L / ".venv")], check=True)
        subprocess.run([str(py), "-m", "pip", "install", "-q", *PINS], check=True)
    return py


HF_STEP = r"""
import sys
from huggingface_hub import snapshot_download
repo, out, *pat = sys.argv[1:]
snapshot_download(repo, repo_type='dataset', local_dir=out, allow_patterns=pat, max_workers=8)
"""

F360_STEP = r"""
import json, os, sys, py7zr
arc, out = sys.argv[1:]
with py7zr.SevenZipFile(arc) as z:
    names = [n for n in z.getnames() if '/joint/joint_set_' in n and n.endswith('.json')]
    z.extract(path=os.path.dirname(arc), targets=names)
R = os.path.dirname(arc)
w = open(out, 'w'); n = 0
for root, _d, fs in os.walk(R):
    for f in sorted(fs):
        if not (f.startswith('joint_set_') and f.endswith('.json')):
            continue
        try:
            d = json.load(open(os.path.join(root, f)))
        except Exception:
            continue
        js = []
        for j in d.get('joints', []):
            m = j.get('joint_motion', {}); g1 = j.get('geometry_or_origin_one', {}); g2 = j.get('geometry_or_origin_two', {})
            js.append(dict(name=j.get('name'), type=m.get('joint_type'), axis=m.get('rotation_axis') or m.get('slide_direction'),
                           g1=g1.get('geometry_type'), s1=(g1.get('entity_one') or {}).get('surface_type'), g2=g2.get('geometry_type'),
                           s2=(g2.get('entity_one') or {}).get('surface_type'), offset=(j.get('offset') or {}).get('value'), flip=j.get('is_flipped')))
        holes = d.get('holes') or []
        w.write(json.dumps(dict(id=f[:-5], b1=d.get('body_one'), b2=d.get('body_two'), joints=js, n_contacts=len(d.get('contacts') or []),
                                holes=[dict(t=h.get('type'), d=h.get('diameter'), depth=h.get('depth')) for h in holes][:20])) + '\n')
        n += 1
print(n)
"""


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--library", default=os.environ.get("FORM_LIBRARY", "~/FORM-library"))
    ap.add_argument("--accept-licence", action="store_true", help="accept each set's licence (printed first)")
    ap.add_argument("--sets", default=",".join(SETS), help="comma-separated: " + ", ".join(SETS))
    ap.add_argument("--no-index", action="store_true", help="download only")
    ap.add_argument("--keep-archives", action="store_true", help="keep the Fusion 360 archive after summarising it")
    a = ap.parse_args(argv)
    L = Path(a.library).expanduser().resolve()
    want = [s for s in a.sets.split(",") if s]
    unknown = [s for s in want if s not in SETS]
    if unknown:
        raise SystemExit(f"unknown sets: {unknown}")
    say("These sets are downloaded from their publishers, for your own study, under the publishers' terms:")
    for s in want:
        d = SETS[s]
        say(f"  {d['name']}\n    licence: {d['licence']}\n    source: {d['url']}\n    size: {d['size']}")
    if not a.accept_licence:
        say("Nothing downloaded. Run again with --accept-licence to accept these licences.")
        return 2
    if not (L / "index.sqlite").exists():
        raise SystemExit(f"{L} has no library. Install the redistributable pack first (see README).")
    R = L / "raw"
    py = None

    def hf(repo, out, *pat):
        nonlocal py
        py = py or venv_python(L)
        subprocess.run([str(py), "-I", "-c", HF_STEP, repo, str(out), *pat], check=True)

    def get_copyleft_libs():
        for repo in COPYLEFT_LIBS:
            d = R / "copyleft" / repo.replace("/", "_")
            if not d.exists():
                try:
                    subprocess.run(["git", "clone", "-q", "--depth", "1", f"https://github.com/{repo}", str(d)],
                                   check=True, timeout=600, env=dict(os.environ, GIT_TERMINAL_PROMPT="0"))
                except (subprocess.SubprocessError, OSError):
                    shutil.rmtree(d, ignore_errors=True)        # never leave half a clone that looks fetched
                    raise
                shutil.rmtree(d / ".git", ignore_errors=True)

    def get_github_repos():
        picks = json.loads((L / "research" / "gh_pick.json").read_text(encoding="utf-8"))
        for cls, repo, *_ in picks:
            if cls in ("copyleft", "study_only") and not BANNED.search(repo):
                git_sparse(repo, R / "gh" / cls / repo.replace("/", "__", 1))

    def get_cad_recode():
        hf_git("filapro/cad-recode-v1.5", R / "study_only" / "cad_recode", "/README.md", "/LICENSE*", "/val/",
               *[f"/train/batch_{i:02d}/" for i in range(20)])

    def get_gencad_code():
        hf("CADCODER/GenCAD-Code", R / "study_only" / "gencad_code", "README.md", "data/*")

    def get_text2cadquery():
        out = R / "study_only" / "text2cadquery"
        if not (out / "CQ").exists():
            z = download(SETS["text2cadquery"]["get"], out / "CadQuery.zip")
            import zipfile
            with zipfile.ZipFile(z) as zf:
                for m in zf.infolist():
                    p = Path(m.filename)
                    if m.is_dir() or p.is_absolute() or ".." in p.parts or p.parts[0] != "CQ" or p.suffix != ".py":
                        continue
                    t = out / p
                    t.parent.mkdir(parents=True, exist_ok=True)
                    t.write_bytes(zf.read(m))
            z.unlink()

    def get_deepcad():
        t = download(SETS["deepcad"]["url"], R / "study_only" / "deepcad" / "data.tar")
        with tarfile.open(t) as tf:                     # check it opens; the indexer reads it in place
            tf.getmember("data/cad_json.tar.gz")

    def get_f360_joint():
        nonlocal py
        out = R / "study_only" / "f360_joint"
        if not (out / "joint_sets.jsonl").exists():
            arc = download("https://fusion-360-gallery-dataset.s3.us-west-2.amazonaws.com/assembly/j1.0.0/j1.0.0.7z",
                           out / "j1.0.0.7z")
            py = py or venv_python(L)
            subprocess.run([str(py), "-I", "-c", F360_STEP, str(arc), str(out / "joint_sets.jsonl")], check=True)
            shutil.rmtree(out / "j1.0.0", ignore_errors=True)
            if not a.keep_archives:
                arc.unlink()

    # One source that is gone, refused or down never stops the others: it is skipped, named, and the rest is indexed.
    steps = {"copyleft_libs": get_copyleft_libs, "github_repos": get_github_repos, "cad_recode": get_cad_recode,
             "gencad_code": get_gencad_code, "text2cadquery": get_text2cadquery, "deepcad": get_deepcad,
             "f360_joint": get_f360_joint}
    got, skipped = [], []
    for s in want:
        try:
            steps[s]()
            got.append(s)
        except (Exception, SystemExit) as e:          # noqa: BLE001 - a publisher's failure must not block the rest
            skipped.append({"set": s, "reason": str(e) or type(e).__name__})
            say(f"skipped {SETS[s]['name']}: {e}")
    (L / "study.json").write_text(json.dumps({"sets": got, "skipped": skipped, "fetched": time.strftime("%Y-%m-%dT%H:%M:%S")}, indent=1),
                                  encoding="utf-8")
    if a.no_index:
        say("Downloaded. Index not rebuilt (--no-index).")
        return 0
    ensure_pack(L)
    py = py or venv_python(L)
    say("Rebuilding the index with the study sets (several minutes)...")
    env = dict(os.environ, FORM_LIBRARY=str(L))
    subprocess.run([str(py), "-I", str(L / "scripts" / "build_index.py")], check=True, env=env)
    say(f"Done. The library in {L} now holds the study sets; rows not marked ship are for study only.")
    if skipped:
        say("Skipped (their publishers could not be reached; run again later to try them): "
            + ", ".join(SETS[x["set"]]["name"] for x in skipped))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except DownloadFailed as e:
        sys.exit(str(e))
