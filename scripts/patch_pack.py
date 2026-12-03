"""Make a patch release of the pack from a published one: same files, with every path made safe for Windows.

    uv run --with pyarrow python -I scripts/patch_pack.py --src DIR_WITH_1.0.0_ASSETS --version 1.0.1 --dist DIST

form-library 1.0.0 shipped two FreeCAD STEP files under "Wheel-RC-1:8-17mm-hex". Windows refuses ":" in a name, so the
study library could not be installed there. This rewrites each archive with safe names, points the index rows
(index.sqlite and index.parquet, column path) at them, and writes a new manifest.json and SHA256SUMS. File contents
are unchanged except the two index files. Licences and attributions are carried over from the source manifest as they
are. Nothing is downloaded or run from the library.
"""
import argparse, copy, datetime, hashlib, io, json, os, re, sqlite3, sys, tarfile, tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_pack import MAX_ASSET, sha256, win_safe  # noqa: E402

INDEX = ('index.sqlite', 'index.parquet')


def patch_sqlite(data: bytes, ren: dict) -> bytes:
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, 'index.sqlite')
        open(p, 'wb').write(data)
        con = sqlite3.connect(p)
        n = 0
        for old, new in ren.items():
            n += con.execute('update m set path = ? where path = ?', (new, old)).rowcount
        con.commit()
        con.execute('vacuum')
        con.close()
        assert n == len(ren), ('index.sqlite rows renamed', n, len(ren))
        return open(p, 'rb').read()


def patch_parquet(data: bytes, ren: dict) -> bytes:
    import pyarrow as pa, pyarrow.parquet as pq
    t = pq.read_table(io.BytesIO(data))
    col = t.column('path').to_pylist()
    hit = sum(1 for x in col if x in ren)
    assert hit == len(ren), ('index.parquet rows renamed', hit, len(ren))
    i = t.schema.get_field_index('path')
    t = t.set_column(i, t.schema.field(i), pa.array([ren.get(x, x) for x in col], type=t.schema.field(i).type))
    out = io.BytesIO()
    pq.write_table(t, out, compression=pq.ParquetFile(io.BytesIO(data)).metadata.row_group(0).column(0).compression.lower())
    return out.getvalue()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--src', required=True, help='folder with the published manifest.json and archives')
    ap.add_argument('--version', required=True)
    ap.add_argument('--dist', required=True)
    ap.add_argument('--replace', action='append', default=[], metavar='PATH=FILE',
                    help='ship FILE in place of the pack file PATH (e.g. fetch_study.py=fetch_study.py)')
    a = ap.parse_args()
    repl = dict(r.split('=', 1) for r in a.replace)
    src = json.load(open(os.path.join(a.src, 'manifest.json')))
    os.makedirs(a.dist, exist_ok=True)

    ren = {f['path']: win_safe(f['path']) for f in src['files'] if win_safe(f['path']) != f['path']}
    new_paths = [ren.get(f['path'], f['path']) for f in src['files']]
    assert len(set(new_paths)) == len(new_paths), 'two files would share a name after renaming'
    print(f'{len(ren)} paths renamed:', *[f'  {k}\n    -> {v}' for k, v in ren.items()], sep='\n', flush=True)

    man = copy.deepcopy(src)
    man['version'] = a.version
    man['created'] = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds')
    by_path = {f['path']: f for f in man['files']}
    archives = []
    for arc in src['archives']:
        old_name, name = arc['name'], arc['name'].replace(f"-{src['version']}-", f'-{a.version}-')
        gz = old_name.endswith('.gz')
        out = os.path.join(a.dist, name)
        n = 0
        with tarfile.open(os.path.join(a.src, old_name), 'r:*') as tin, \
                (tarfile.open(out, 'w:gz', compresslevel=6) if gz else tarfile.open(out, 'w')) as tout:
            for m in tin:
                assert m.isfile(), (old_name, m.name)
                f = by_path[m.name]
                data = tin.extractfile(m).read()
                assert hashlib.sha256(data).hexdigest() == f['sha256'], ('sha256', m.name)
                if m.name in repl:
                    data = open(repl.pop(m.name), 'rb').read()
                    f['sha256'], f['size'] = hashlib.sha256(data).hexdigest(), len(data)
                if m.name in INDEX and ren:
                    data = (patch_sqlite if m.name.endswith('.sqlite') else patch_parquet)(data, ren)
                    f['sha256'], f['size'] = hashlib.sha256(data).hexdigest(), len(data)
                m2 = copy.copy(m)
                m2.name, m2.size = ren.get(m.name, m.name), len(data)
                m2.pax_headers = {k: v for k, v in m.pax_headers.items() if k not in ('path', 'size')}   # else the old name wins
                tout.addfile(m2, io.BytesIO(data))
                f['path'], f['archive'] = m2.name, name
                n += 1
        assert n == arc['files'], (old_name, n, arc['files'])
        size = os.path.getsize(out)
        assert size <= MAX_ASSET, (name, size)
        archives.append(dict(arc, name=name, size=size, sha256=sha256(out)))
        print(name, size, flush=True)
    assert not repl, ('not in the pack', list(repl))
    man['archives'] = archives
    man['files'].sort(key=lambda x: x['path'])
    bad = [f['path'] for f in man['files'] if win_safe(f['path']) != f['path']]
    assert not bad, bad
    json.dump(man, open(os.path.join(a.dist, 'manifest.json'), 'w'), indent=1)
    with open(os.path.join(a.dist, 'SHA256SUMS'), 'w') as f:
        for n in [x['name'] for x in archives] + ['manifest.json']:
            f.write(f"{sha256(os.path.join(a.dist, n))}  {n}\n")
    print(len(man['files']), 'files in', len(archives), 'archives')


if __name__ == '__main__':
    main()
