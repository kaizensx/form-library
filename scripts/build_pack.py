"""Stage and package the redistributable Form Studio library pack.

Run after `build_index.py --pack --out PACK`:

    .venv/bin/python -I scripts/build_pack.py --pack PACK --dist DIST --version 1.0.0

It copies only the files the ship-only index points at (plus each source's licence files, the embedding model and
the curated ship items), checks every file's licence against the allow-list, writes manifest.json with one entry per
file (path, source, licence, attribution, sha256), packs the tree into archives of at most 2 GB and writes SHA256SUMS.
Nothing is executed from the library; files are read as bytes.
"""
import argparse, collections, datetime, glob, hashlib, json, os, re, shutil, sqlite3, sys, tarfile

ALLOW = {'MIT', 'Apache-2.0', 'BSD-2-Clause', 'BSD-3-Clause', 'CC0-1.0', 'CC-BY-3.0', 'CC-BY-4.0'}
BANNED = re.compile(r'earthtojake|texttocad|text-to-cad\.studio', re.I)
MAX_ASSET = 2_000_000_000

LIBS = {  # folder under raw/ship -> (source id, SPDX, upstream URL)
    'BelfrySCAD_BOSL2': ('BOSL2', 'BSD-2-Clause', 'https://github.com/BelfrySCAD/BOSL2'),
    'CadQuery_cadquery': ('cadquery', 'Apache-2.0', 'https://github.com/CadQuery/cadquery'),
    'CadQuery_cadquery-contrib': ('cadquery-contrib', 'MIT', 'https://github.com/CadQuery/cadquery-contrib'),
    'CadQuery_cadquery-plugins': ('cadquery-plugins', 'Apache-2.0', 'https://github.com/CadQuery/cadquery-plugins'),
    'adrianschlatter_threadlib': ('threadlib', 'BSD-3-Clause', 'https://github.com/adrianschlatter/threadlib'),
    'cqparts_cqparts': ('cqparts', 'Apache-2.0', 'https://github.com/cqparts/cqparts'),
    'gumyr_bd_warehouse': ('bd_warehouse', 'Apache-2.0', 'https://github.com/gumyr/bd_warehouse'),
    'gumyr_build123d': ('build123d', 'Apache-2.0', 'https://github.com/gumyr/build123d'),
    'gumyr_cq_warehouse': ('cq_warehouse', 'Apache-2.0', 'https://github.com/gumyr/cq_warehouse'),
    'meadiode_cq_gears': ('cq_gears', 'Apache-2.0', 'https://github.com/meadiode/cq_gears'),
    'rcolyer_threads-scad': ('threads-scad', 'CC0-1.0', 'https://github.com/rcolyer/threads-scad'),
    'FreeCAD__FreeCAD-library': ('freecad_library', 'CC-BY-3.0', 'https://github.com/FreeCAD/FreeCAD-library'),
    'automate': ('automate', 'CC0-1.0', 'https://zenodo.org/records/7776208'),
}
MODEL = ('potion-base-8M', 'MIT', 'https://huggingface.co/minishlab/potion-base-8M')


WIN_BAD = re.compile(r'[<>:"|?*\\\x00-\x1f]')
WIN_RESERVED = {'CON', 'PRN', 'AUX', 'NUL', *(f'COM{i}' for i in range(1, 10)), *(f'LPT{i}' for i in range(1, 10))}


def win_safe(rel):
    """The path with every part made valid on Windows: no <>:"|?*\\ or control characters, no trailing dot or space,
    no reserved device name. form-library 1.0.0 shipped "Wheel-RC-1:8-17mm-hex" and could not be installed there."""
    out = []
    for part in rel.split('/'):
        q = WIN_BAD.sub('-', part).rstrip(' .') or '-'
        if q.split('.')[0].upper() in WIN_RESERVED:
            q = '_' + q
        out.append(q)
    return '/'.join(out)


def make_win_safe(root, index_files=('index.sqlite', 'index.parquet')):
    """Rename every file whose path Windows refuses (win_safe) and point the index rows at the new names, in place.
    Returns {old: new}. Names are never refused one by one: the builder fixes them, then packs."""
    ren = {}
    for d, _ds, fs in os.walk(root):
        for f in fs:
            rel = os.path.relpath(os.path.join(d, f), root).replace(os.sep, '/')
            if win_safe(rel) != rel:
                ren[rel] = win_safe(rel)
    for old, new in sorted(ren.items()):
        dst = os.path.join(root, new)
        assert not os.path.exists(dst), ('two names map to one on Windows', old, new)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        os.rename(os.path.join(root, old), dst)
    if ren:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import patch_pack
        for name in index_files:
            p = os.path.join(root, name)
            if not os.path.exists(p):
                continue
            data = open(p, 'rb').read()
            hit = {o: n for o, n in ren.items() if o.encode() in data}  # only the rows the index holds
            if hit:
                data = (patch_pack.patch_sqlite if name.endswith('.sqlite') else patch_pack.patch_parquet)(data, hit)
                open(p, 'wb').write(data)
        for old, new in sorted(ren.items()):
            print('renamed for Windows:', old, '->', new)
    return ren


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


def copyright_line(lic_dir):
    for f in sorted(glob.glob(lic_dir + '/LICEN[CS]E*') + glob.glob(lic_dir + '/COPYING*')):
        if os.path.isfile(f):
            for ln in open(f, errors='replace').read(20000).splitlines():
                if (re.match(r'\s*(Copyright|\(c\)|©)\s*\S', ln, re.I) and re.search(r'(19|20)\d\d', ln)
                        and not re.search(r'\[yyyy\]|\{yyyy\}|<year>|owner\]|notice', ln, re.I)):
                    return re.sub(r'\s+', ' ', ln.strip())[:200]
    return ''


def link(src, dst):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if os.path.exists(dst):
        return
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--library', default=os.path.expanduser(os.environ.get('FORM_LIBRARY', '~/FORM-library')))
    ap.add_argument('--pack', required=True, help='output of build_index.py --pack --out')
    ap.add_argument('--dist', required=True)
    ap.add_argument('--version', required=True)
    ap.add_argument('--repo', default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    a = ap.parse_args()
    L, P, D = os.path.abspath(a.library), os.path.abspath(a.pack), os.path.abspath(a.dist)
    os.makedirs(D, exist_ok=True)
    gh_key = {repo: key for _c, repo, key, *_ in json.load(open(L + '/research/gh_pick.json'))}
    spdx = {'mit': 'MIT', 'apache-2.0': 'Apache-2.0', 'bsd-2-clause': 'BSD-2-Clause', 'bsd-3-clause': 'BSD-3-Clause',
            'cc0-1.0': 'CC0-1.0', 'cc-by-4.0': 'CC-BY-4.0'}

    con = sqlite3.connect(P + '/index.sqlite')
    rows = con.execute('select id, source, licence, status, path from m').fetchall()
    ids = {r[0] for r in rows}
    src_of = {}   # top folder (raw/ship/X or raw/gh/ship/X) -> (source, spdx, url, attribution)
    for rid, source, lic, status, path in rows:
        assert status == 'ship' and lic in ALLOW and not BANNED.search(rid + path), rid
        base = path.split('#')[0]
        parts = base.split('/')
        top = '/'.join(parts[:4] if parts[1] == 'gh' else parts[:3])
        if top not in src_of:
            if parts[1] == 'gh':
                repo = parts[3].replace('__', '/', 1)
                assert spdx.get(gh_key.get(repo)) == lic, (repo, lic)
                url = 'https://github.com/' + repo
                name = repo
            else:
                name, lic0, url = LIBS[parts[2]]
                assert lic0 == lic, (parts[2], lic)
            cr = copyright_line(L + '/' + top)
            src_of[top] = (source, lic, url, f'{name} ({url}), {lic}' + (f'; {cr}' if cr else ''))
        link(L + '/' + base, P + '/' + base)
    # licence and readme files of every source folder
    for top in src_of:
        for f in glob.glob(L + '/' + top + '/LICEN[CS]E*') + glob.glob(L + '/' + top + '/COPYING*'):
            if os.path.isfile(f):
                link(f, P + '/' + os.path.relpath(f, L))
    # embedding model
    for f in glob.glob(L + '/models/potion-base-8M/*'):
        link(f, P + '/models/potion-base-8M/' + os.path.basename(f))
    # curated: ship items whose row is in the pack and whose licence is allowed
    cur = []
    os.makedirs(P + '/curated/ship', exist_ok=True)
    for c in json.load(open(L + '/curated/curated.json')):
        if c['status'] != 'ship' or c['licence'] not in ALLOW or c['id'] not in ids or BANNED.search(c['id']):
            continue
        rel = 'curated/ship/' + os.path.basename(c['file'])
        link(c['file'], P + '/' + rel)
        c = dict(c, file=rel, origin=os.path.relpath(c['origin'].split('#')[0], L) + ('#' + c['origin'].split('#', 1)[1] if '#' in c['origin'] else ''))
        cur.append(c)
    json.dump(cur, open(P + '/curated/curated.json', 'w'), indent=1)
    # metadata and code
    cat = [c for c in json.load(open(L + '/catalogue.json')) if c.get('status') == 'ship' and c['id'] != 'nist_pmi']
    json.dump(cat, open(P + '/catalogue.json', 'w'), indent=1)
    # NOTICE.md: every redistributed source with its licence and attribution line
    cnt = collections.Counter()
    for _rid, _s, _l, _st, path in rows:
        parts = path.split('#')[0].split('/')
        cnt['/'.join(parts[:4] if parts[1] == 'gh' else parts[:3])] += 1
    lines = ['# NOTICE and attribution', '',
             f'Form Studio library pack {a.version}. This pack redistributes files from the sources below, each under its own licence.',
             'The licence text of each source is included in the pack next to its files (LICENSE, COPYING or README in the source folder).',
             'Our own code and the index format are licensed under AGPL-3.0-or-later (see LICENSE). Nothing from study-only, copyleft or unlicensed sources is included.', '',
             '| Source | Licence | Rows | Attribution |', '|---|---|---|---|',
             f'| {MODEL[0]} (embedding model) | {MODEL[1]} | - | {MODEL[0]} by MinishLab ({MODEL[2]}) |']
    for top in sorted(src_of, key=lambda t: (t.startswith('raw/gh'), t.lower())):
        s_, lic, url, att = src_of[top]
        lines.append(f'| [{top.split("/")[-1].replace("__", "/", 1)}]({url}) | {lic} | {cnt[top]} | {att.replace("|", "/")} |')
    lines += ['', 'AutoMate (Jones et al., "AutoMate: A Dataset and Learning Approach for Automatic Mating of CAD Assemblies", 2021) is CC0-1.0;',
              'credit is given though not required. FreeCAD-library parts are CC-BY-3.0: credit "FreeCAD-library contributors" and link the source when you reuse them.', '']
    open(a.repo + '/NOTICE.md', 'w').write('\n'.join(lines))
    for f in ('query.py', 'NOTICE.md', 'LICENSE', 'fetch_study.py', 'scripts/build_index.py'):
        os.makedirs(os.path.dirname(P + '/' + f), exist_ok=True)
        shutil.copy2(a.repo + '/' + f, P + '/' + f)
    # the repository list fetch_study.py and build_index.py read (names and licence keys only)
    os.makedirs(P + '/research', exist_ok=True)
    picks = [p for p in json.load(open(L + '/research/gh_pick.json')) if not BANNED.search(json.dumps(p))]
    json.dump(picks, open(P + '/research/gh_pick.json', 'w'))
    # AutoMate's table and readme: build_index.py reads the table when the index is rebuilt locally
    for f in ('assemblies.parquet', 'README.md'):
        link(L + '/raw/ship/automate/' + f, P + '/raw/ship/automate/' + f)

    # per-file manifest
    def meta(rel):
        parts = rel.split('/')
        if rel.startswith('raw/'):
            top = '/'.join(parts[:4] if parts[1] == 'gh' else parts[:3])
            s, lic, url, att = src_of[top]
            return s, lic, att
        if rel.startswith('models/'):
            return MODEL[0], MODEL[1], f'{MODEL[0]} by MinishLab ({MODEL[2]}), MIT'
        if rel.startswith('curated/ship/'):
            c = next(x for x in cur if x['file'] == rel)
            top = '/'.join(c['origin'].split('/')[:4] if c['origin'].split('/')[1] == 'gh' else c['origin'].split('/')[:3])
            s, lic, url, att = src_of[top]
            return s, lic, att
        return 'form-library', 'AGPL-3.0-or-later', 'Form Studio library (https://github.com/kaizensx/form-library), AGPL-3.0-or-later; index metadata derived from the sources in NOTICE.md'
    make_win_safe(P)  # names Windows refuses are renamed (and their index rows), never shipped
    files = []
    for root, _d, fs in os.walk(P):
        for f in fs:
            full = os.path.join(root, f)
            rel = os.path.relpath(full, P)
            if rel == 'manifest.json':
                continue
            s, lic, att = meta(rel)
            # our own scripts carry the exclusion pattern itself; every other text file is scanned
            if not rel.endswith(('.npy', '.parquet', '.sqlite', '.safetensors', '.tar', '.zip')) and \
                    rel not in ('fetch_study.py', 'scripts/build_index.py'):
                assert not BANNED.search(open(full, errors='replace').read()), ('excluded project named in', rel)
            # the redistributed files must be on the allow-list; our own scripts and index are AGPL-3.0-or-later
            assert lic in ALLOW or (s == 'form-library' and lic == 'AGPL-3.0-or-later'), (rel, lic)
            # make_win_safe renamed every name Windows refuses; this only proves it
            assert win_safe(rel) == rel, ('not a valid name on Windows', rel, '->', win_safe(rel))
            files.append(dict(path=rel, source=s, licence=lic, attribution=att, size=os.path.getsize(full), sha256=sha256(full)))
    files.sort(key=lambda x: x['path'])

    # archives: core, code, freecad STEP, automate
    def group(rel):
        if rel.startswith('raw/ship/automate/'):
            return 'automate'
        if rel.startswith('raw/ship/FreeCAD__FreeCAD-library/'):
            return 'step'
        if rel.startswith('raw/'):
            return 'code'
        return 'core'
    groups = collections.defaultdict(list)
    for f in files:
        groups[group(f['path'])].append(f)
    archives = []
    for g in ('core', 'code', 'step', 'automate'):
        name = f'form-library-{a.version}-{g}.tar' + ('' if g == 'automate' else '.gz')
        out = D + '/' + name
        with tarfile.open(out, 'w' if g == 'automate' else 'w:gz', compresslevel=6) if g != 'automate' else tarfile.open(out, 'w') as t:
            for f in groups[g]:
                t.add(P + '/' + f['path'], arcname=f['path'], recursive=False)
        size = os.path.getsize(out)
        assert size <= MAX_ASSET, (name, size)
        archives.append(dict(name=name, part=g, size=size, sha256=sha256(out), files=len(groups[g])))
        for f in groups[g]:
            f['archive'] = name
        print(name, size, flush=True)

    by_src = dict(collections.Counter(r[1] if not r[1].startswith('gh:') else 'github' for r in rows))
    by_lic = dict(collections.Counter(r[2] for r in rows))
    manifest = dict(name='form-library', version=a.version, created=datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds'),
                    schema=1, licence_allow=sorted(ALLOW), archives=archives,
                    rows=dict(total=len(rows), by_source=by_src, by_licence=by_lic, curated=len(cur)),
                    files=files)
    json.dump(manifest, open(D + '/manifest.json', 'w'), indent=1)
    json.dump(manifest, open(P + '/manifest.json', 'w'), indent=1)
    with open(D + '/SHA256SUMS', 'w') as f:
        for n in [x['name'] for x in archives] + ['manifest.json']:
            f.write(f'{sha256(D + "/" + n)}  {n}\n')
    print(json.dumps(manifest['rows'], indent=1), len(files), 'files')


if __name__ == '__main__':
    main()
