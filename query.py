#!/usr/bin/env python3
"""Query the FORM CAD study library.

  ~/FORM-library/.venv/bin/python -I ~/FORM-library/query.py "worm gear reducer housing" --k 8 [--ship-only] [--kind assembly] [--json]

Hybrid ranking: text embedding (model2vec) + FTS5 bm25 + feature-signature match (holes/threads/gears/joints asked for)
+ source prior (engineered libraries over procedural sets) + complexity. One hit per structural family.
Reads data only; never executes library code.
"""
import argparse, json, os, re, sqlite3, sys, time, zipfile
import numpy as np

L = os.path.dirname(os.path.abspath(__file__))
OPK = json.load(open(L + '/sig_cols.json'))
WANT = {  # words in the request -> signature columns that should be non-zero
    'hole': ['hole'], 'bolt': ['hole', 'thread'], 'screw': ['thread'], 'thread': ['thread'], 'threaded': ['thread'], 'nut': ['thread'],
    'gear': ['gear'], 'gearbox': ['gear'], 'sprocket': ['gear'], 'rack': ['gear'], 'worm': ['gear', 'helix'],
    'hinge': ['joint'], 'joint': ['joint'], 'assembly': ['assembly'], 'mechanism': ['joint'], 'linkage': ['joint'], 'slider': ['joint'],
    'fillet': ['fillet'], 'rounded': ['fillet'], 'chamfer': ['chamfer'], 'shell': ['shell'], 'hollow': ['shell'], 'enclosure': ['shell'],
    'loft': ['loft'], 'sweep': ['sweep'], 'spring': ['helix', 'sweep'], 'helix': ['helix'], 'revolve': ['revolve'], 'knob': ['revolve'],
    'pattern': ['pattern'], 'array': ['pattern'], 'mirror': ['mirror'], 'text': ['text'], 'engrave': ['text'],
}
_model = None

def model():
    global _model
    if _model is None:
        from model2vec import StaticModel
        _model = StaticModel.from_pretrained(L + '/models/potion-base-8M')
    return _model

def resolve(path):
    """Index paths are relative to the library root in the published pack, absolute in older local builds."""
    return path if os.path.isabs(path) else os.path.join(L, path)

def snippet(row, lines=28):
    path, code = resolve(row['path']), row['code']
    if code:
        return '\n'.join(code.splitlines()[:lines])
    try:
        if '#' in path:
            base, inner = path.split('#', 1)
            if base.endswith('.zip'):
                return json.dumps(json.loads(zipfile.ZipFile(base).read(inner)).get('mates', [])[:4], indent=0)[:1500]
            if base.endswith('.jsonl'):
                ex = json.loads(row['extra'] or '{}').get('joint')
                return json.dumps(ex, indent=0)[:1500] if ex else ''
            return '(inside archive: ' + path + ')'
        if row['format'] == 'step':
            return '(STEP B-rep; bbox %s mm; faces %s)' % (row['bbox'], json.loads(row['extra'] or '{}').get('faces'))
        with open(path, errors='replace') as f:
            return ''.join(f.readline() for _ in range(lines))
    except Exception as e:
        return f'(unreadable: {e})'

def notes(row, curated):
    if row['id'] in curated:
        return curated[row['id']]
    f = json.loads(row['feats'])
    used = [k for k in ('revolve', 'loft', 'sweep', 'fillet', 'chamfer', 'shell', 'hole', 'pattern', 'mirror', 'spline', 'helix', 'thread', 'gear', 'joint') if f.get(k)]
    ex = json.loads(row['extra'] or '{}')
    s = 'ops: ' + (', '.join(f'{k}x{f[k]}' for k in used) or 'sketch+extrude only')
    if ex.get('mates'): s += '; mates ' + ', '.join(f'{k}:{v}' for k, v in ex['mates'].items())
    if ex.get('relations'): s += '; relations ' + ', '.join(r for r in ex['relations'] if r)
    return s

def search(q, k=8, ship_only=False, kind=None, fmt=None, source=None):
    t0 = time.perf_counter()
    con = sqlite3.connect(f'file:{L}/index.sqlite?mode=ro', uri=True)
    con.row_factory = sqlite3.Row
    E = np.load(L + '/emb.f16.npy', mmap_mode='r')
    S = np.load(L + '/sig.f32.npy', mmap_mode='r')
    qv = model().encode([q])[0].astype(np.float16)
    qv /= np.linalg.norm(qv) + 1e-9
    cos = (E @ qv).astype(np.float32)                      # semantic
    words = re.findall(r'[a-z0-9]+', q.lower())
    want = sorted({c for w in words for c in WANT.get(w.rstrip('s'), WANT.get(w, []))})
    cand = np.argpartition(-cos, 3000)[:3000]
    fts = re.sub(r'[^a-z0-9 ]', ' ', q.lower()).split()
    bm = {}
    if fts:
        try:
            for r in con.execute('select rowid, bm25(fts) b from fts where fts match ? order by b limit 3000', (' OR '.join(fts),)):
                bm[r[0]] = -r[1]
        except sqlite3.OperationalError:
            pass
    ids = np.unique(np.concatenate([cand, np.fromiter(bm.keys(), dtype=np.int64, count=len(bm))])).astype(np.int64)
    bmax = max(bm.values()) if bm else 1.0
    sc = cos[ids].copy()
    sc += 0.25 * np.array([bm.get(int(i), 0.0) / bmax for i in ids], np.float32)
    sig = S[ids]
    if want:
        cols = [OPK.index(c) for c in want]
        sc += 0.12 * (sig[:, cols] > 0).mean(1)
    sc += 0.06 * sig[:, OPK.index('complexity')]
    rows = {r['i']: r for r in con.execute(f"select * from m where i in ({','.join(map(str, ids.tolist()))})")}
    pri = np.array([rows[int(i)]['prior'] for i in ids], np.float32)
    sc += 0.18 * pri
    curated = {}
    cp = L + '/curated/curated.json'
    if os.path.exists(cp):
        curated = {c['id']: c['notes'] for c in json.load(open(cp))}
        sc += 0.1 * np.array([int(rows[int(i)]['id'] in curated) for i in ids], np.float32)
    out, fam = [], set()
    for j in np.argsort(-sc):
        r = rows[int(ids[j])]
        if ship_only and r['status'] != 'ship': continue
        if kind and r['kind'] != kind: continue
        if fmt and r['format'] != fmt: continue
        if source and not r['source'].startswith(source): continue
        key = r['family'] or r['id']
        if key in fam: continue
        fam.add(key)
        out.append(dict(score=round(float(sc[j]), 3), id=r['id'], name=r['name'], source=r['source'], licence=r['licence'], status=r['status'],
                        format=r['format'], kind=r['kind'], category=r['cat'], path=resolve(r['path']), notes=notes(r, curated), snippet=snippet(r)))
        if len(out) >= k: break
    return out, time.perf_counter() - t0

if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('q'); ap.add_argument('--k', type=int, default=8); ap.add_argument('--ship-only', action='store_true')
    ap.add_argument('--kind'); ap.add_argument('--format'); ap.add_argument('--source'); ap.add_argument('--json', action='store_true')
    ap.add_argument('--snippet-lines', type=int, default=14)
    a = ap.parse_args()
    t0 = time.perf_counter()
    res, dt = search(a.q, a.k, a.ship_only, a.kind, a.format, a.source)
    if a.json:
        print(json.dumps(dict(query=a.q, seconds=round(dt, 3), results=res), indent=1)); sys.exit()
    for i, r in enumerate(res, 1):
        print(f"[{i}] {r['score']}  {r['name']}  ({r['source']}, {r['format']}, {r['kind']}, {r['category']})")
        print(f"    licence: {r['licence']} [{r['status']}]\n    path: {r['path']}\n    notes: {r['notes']}")
        print('    ' + '\n    '.join(r['snippet'].splitlines()[:a.snippet_lines]))
    print(f'-- {len(res)} results in {dt:.3f} s (search) / {time.perf_counter() - t0:.3f} s (incl. startup)')
