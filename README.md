# form-library

A searchable library of real CAD models for study: parametric code (CadQuery, build123d, OpenSCAD), STEP parts and
assembly mate graphs, with an index that ranks them for a request such as "worm gear reducer housing". Form Studio
uses it as the lowest tier of its design examples. It can also be queried on its own with `query.py`.

The library is read as data. Nothing in it is executed: code files are indexed and shown as text.

## What is in the release

Release [v1.0.3](https://github.com/kaizensx/form-library/releases/tag/v1.0.3) carries the redistributable pack:
164,487 indexed rows and 517 curated, annotated models, all from sources whose licence explicitly permits
redistribution.

| Source | What | Licence | Rows |
|---|---|---|---|
| [AutoMate](https://zenodo.org/records/7776208) | Onshape assembly mate graphs (assemblies with at least 2 parts and 2 mates) | CC0-1.0 | 156,269 |
| [FreeCAD-library](https://github.com/FreeCAD/FreeCAD-library) | Mechanical and robotics parts, STEP | CC-BY-3.0 (attribution required) | 2,435 |
| [build123d](https://github.com/gumyr/build123d) | Examples and library code | Apache-2.0 | 300 |
| [cqparts](https://github.com/cqparts/cqparts) | Parametric parts | Apache-2.0 | 79 |
| [cadquery](https://github.com/CadQuery/cadquery) | Examples | Apache-2.0 | 66 |
| [BOSL2](https://github.com/BelfrySCAD/BOSL2) | OpenSCAD library | BSD-2-Clause | 48 |
| [cq_warehouse](https://github.com/gumyr/cq_warehouse) | Parametric parts | Apache-2.0 | 43 |
| [cadquery-plugins](https://github.com/CadQuery/cadquery-plugins) | Plugins | Apache-2.0 | 31 |
| [bd_warehouse](https://github.com/gumyr/bd_warehouse) | Parametric parts | Apache-2.0 | 30 |
| [cadquery-contrib](https://github.com/CadQuery/cadquery-contrib) | Examples | MIT | 25 |
| [cq_gears](https://github.com/meadiode/cq_gears) | Gears | Apache-2.0 | 14 |
| [threadlib](https://github.com/adrianschlatter/threadlib) | Threads | BSD-3-Clause | 5 |
| [threads-scad](https://github.com/rcolyer/threads-scad) | Threads | CC0-1.0 | 1 |
| GitHub repositories (list in [NOTICE.md](NOTICE.md)) | CadQuery, build123d and OpenSCAD projects | MIT, Apache-2.0, BSD-2/3-Clause, CC0-1.0, CC-BY-4.0 | 5,141 |
| [potion-base-8M](https://huggingface.co/minishlab/potion-base-8M) | Static text-embedding model used by the index | MIT | - |

A GitHub repository is included only when its GitHub licence key and its LICENSE text agree on one of those licences.
Rows by licence: CC0-1.0 156,314; Apache-2.0 2,949; MIT 2,699; CC-BY-3.0 2,435; BSD-2-Clause 82; BSD-3-Clause 6;
CC-BY-4.0 2.

Not included: repositories with no licence, every copyleft source (GPL, LGPL, AGPL, CC-BY-SA, MPL), every
non-commercial or unstated-licence dataset, Unlicense and NIST public-domain files (kept out to hold the pack to the
licences above), and anything from the text-to-cad project or that names it.

Every file in the pack is listed in `manifest.json` with its path, source, SPDX licence, attribution line, size and
SHA-256. [NOTICE.md](NOTICE.md) lists every redistributed source with its licence and attribution, and each source's
own licence file ships next to its files.

### Assets

| Asset | Contents |
|---|---|
| `form-library-1.0.3-core.tar.gz` | index (SQLite + FTS5, Parquet), embeddings, signatures, model, curated set, scripts |
| `form-library-1.0.3-code.tar.gz` | the indexed code files and their licences |
| `form-library-1.0.3-step.tar.gz` | FreeCAD-library STEP parts |
| `form-library-1.0.3-automate.tar` | AutoMate assemblies (zip, read in place) and its table |
| `manifest.json` | version, archives, per-file licence and SHA-256, row counts |
| `SHA256SUMS` | SHA-256 of every archive and of manifest.json |

## Download

In Form Studio: Settings › Modules › Study library › Install. It downloads the archives with a progress bar, checks
each archive's SHA-256 before anything is unpacked, checks every unpacked file against the manifest, and installs to
`$FORM_LIBRARY` or `~/FORM-library`. An interrupted download resumes.

By hand:

```sh
mkdir -p ~/FORM-library && cd ~/FORM-library
gh release download v1.0.3 -R kaizensx/form-library
shasum -a 256 -c SHA256SUMS
for f in form-library-1.0.3-*.tar*; do tar -xf "$f"; done
rm form-library-1.0.3-*.tar*
```

Query it (needs `numpy` and `model2vec`):

```sh
python3 -I query.py "planetary gearbox with bearing" --k 5 --ship-only
```

## Study-only and copyleft sets

These are not redistributed. `fetch_study.py` downloads them from their original publishers on your computer, under
the publishers' terms, and rebuilds the index locally. It prints each licence and needs `--accept-licence`.

**In Form Studio there is nothing to download by hand.** Open Settings › Modules, update **Study library** if it offers
an update, then press Install (or Fetch) on **Study-only sets**. Form Studio downloads every set from its publisher and
rebuilds the index. A source that is gone or down is skipped and named; the others are still fetched. If you extracted
release archives by hand, you do not need them: delete them. If you extracted them into your library folder
(`~/FORM-library`, on Windows `%USERPROFILE%\FORM-library`), delete that folder and install **Study library** again
from Settings › Modules.

| Set | Licence | Source |
|---|---|---|
| CAD-Recode v1.5 | CC-BY-NC-4.0 | [Hugging Face](https://huggingface.co/datasets/filapro/cad-recode-v1.5) |
| GenCAD-Code | none stated (DeepCAD/Onshape derived) | [Hugging Face](https://huggingface.co/datasets/CADCODER/GenCAD-Code) |
| Text-to-CadQuery | none stated; derived from Text2CAD (CC-BY-NC-SA-4.0) | [Hugging Face](https://huggingface.co/datasets/ricemonster/Text-to-CadQuery) |
| DeepCAD | code MIT; data has no licence statement | [DeepCAD](https://github.com/rundiwu/DeepCAD) |
| Fusion 360 Gallery joints | non-commercial research only | [Fusion 360 Gallery](https://github.com/AutodeskAILab/Fusion360GalleryDataset) |
| NopSCADlib, MCAD | GPL-3.0, LGPL-2.1 | [NopSCADlib](https://github.com/nophead/NopSCADlib), [MCAD](https://github.com/openscad/MCAD) |
| Copyleft and unlicensed GitHub repositories | per repository | `research/gh_pick.json` |

```sh
python3 fetch_study.py --library ~/FORM-library --accept-licence
```

Rows from these sets carry `status` `study_only` or `copyleft`. Form Studio shows them as patterns and notes, never as
code to copy.

## Rebuild

From a full local download (`raw/ship`, `raw/gh/ship`, `models/potion-base-8M`, `research/gh_pick.json`):

```sh
python -I scripts/build_index.py --pack --out pack          # ship-only index, paths relative to the library
python -I scripts/curate.py                                  # curated notes (on a full local library)
python -I scripts/build_pack.py --pack pack --dist dist --version 1.0.0
```

`build_index.py` without `--pack` indexes everything present, including the study sets. `build_pack.py` checks every
file's licence against the allow-list, fails if any text file names the excluded project, writes `manifest.json`,
`NOTICE.md` and `SHA256SUMS`, and keeps every archive under 2 GB.

## Support

This library is part of [Form Studio](https://github.com/kaizensx/form-studio). You can support both through
[GitHub Sponsors](https://github.com/sponsors/kaizensx).

## Licence

The scripts and the index format are licensed under AGPL-3.0-or-later (see [LICENSE](LICENSE)). The data keeps the licence of its
source, listed per file in `manifest.json` and per source in [NOTICE.md](NOTICE.md).
