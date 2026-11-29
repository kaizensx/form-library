"""Build the FORM CAD study library index.

Reads downloaded data as text only (never executes it). Run with: .venv/bin/python -I scripts/build_index.py
Outputs: index.sqlite (meta + FTS5), emb.f16.npy (text embeddings), sig.f32.npy (feature signatures), index.parquet.
"""
import glob, hashlib, io, json, math, os, re, sqlite3, sys, tarfile, zipfile, time
import numpy as np

L = os.path.abspath(os.path.expanduser(os.environ.get('FORM_LIBRARY', '~/FORM-library')))
R = L + '/raw'
# Pack mode: build the redistributable index only (licence allow-list below), with paths relative to the library root.
PACK = '--pack' in sys.argv
OUT = os.path.abspath(sys.argv[sys.argv.index('--out') + 1]) if '--out' in sys.argv else L
os.makedirs(OUT, exist_ok=True)
# Licences that explicitly permit redistribution. Anything else stays out of the pack.
ALLOW = {'MIT', 'Apache-2.0', 'BSD-2-Clause', 'BSD-3-Clause', 'CC0-1.0', 'CC-BY-3.0', 'CC-BY-4.0'}
GH_ALLOW = {'mit': 'MIT', 'apache-2.0': 'Apache-2.0', 'bsd-2-clause': 'BSD-2-Clause', 'bsd-3-clause': 'BSD-3-Clause', 'cc0-1.0': 'CC0-1.0', 'cc-by-4.0': 'CC-BY-4.0'}
TEXT_OK = {'MIT': 'MIT', 'Apache-2.0': 'Apache-2.0', 'BSD': 'BSD', 'CC0-1.0': 'CC0-1.0', 'CC-BY': 'CC-BY'}
GH_KEY = {}
if os.path.exists(L + '/research/gh_pick.json'):
    GH_KEY = {repo: key for _cls, repo, key, *_ in json.load(open(L + '/research/gh_pick.json'))}
BANNED = re.compile(r'earthtojake|texttocad|text-to-cad\.studio', re.I)

# ---------- licences per source folder ----------
LIC = {
 'cq_warehouse': ('Apache-2.0', 'ship'), 'bd_warehouse': ('Apache-2.0', 'ship'), 'build123d': ('Apache-2.0', 'ship'),
 'cadquery': ('Apache-2.0', 'ship'), 'cadquery-contrib': ('MIT', 'ship'), 'cadquery-plugins': ('Apache-2.0', 'ship'),
 'cq_gears': ('Apache-2.0', 'ship'), 'cqparts': ('Apache-2.0', 'ship'), 'BOSL2': ('BSD-2-Clause', 'ship'),
 'threads-scad': ('CC0-1.0', 'ship'), 'threadlib': ('BSD-3-Clause', 'ship'), 'NopSCADlib': ('GPL-3.0', 'copyleft'),
 'MCAD': ('LGPL-2.1', 'copyleft'),
}

# ---------- feature extraction from code text ----------
OPS = {
 'extrude': r'\.extrude\(|extrude\(|linear_extrude|\.cutBlind\(|\.cutThruAll\(|Extrusion|\.pad\(',
 'revolve': r'revolve\(|rotate_extrude|\.revolve',
 'loft': r'\bloft\(|\.loft\(',
 'sweep': r'\bsweep\(|\.sweep\(|path_sweep|path_extrude',
 'fillet': r'fillet\(|\.fillet|rounding\s*=|round_corners|offset\(r\s*=',
 'chamfer': r'chamfer',
 'shell': r'\.shell\(|\boffset_3d|\bshell\(',
 'hole': r'hole\(|Hole\(|cboreHole|cskHole|CounterBore|CounterSink|screw_hole|nut_trap|\bholes?\b',
 'pattern': r'polarArray|rarray|PolarLocations|GridLocations|HexLocations|pushPoints|\bfor\s*\(|xcopies|ycopies|zrot_copies|grid_copies|rot_copies',
 'mirror': r'mirror',
 'boolean': r'\.cut\(|\.union\(|\.intersect\(|difference\(\)|union\(\)|intersection\(\)|\bMode\.SUBTRACT|\s-\s*\w+\(',
 'hull': r'\bhull\(\)|minkowski\(',
 'spline': r'spline|bezier|nurbs|BSpline',
 'helix': r'helix|Helix',
 'thread': r'(?<![\w.])thread(?!ing)|(?<![\w.])Thread(?!Pool|ing|\.)|metric_screw|IsoThread|threaded_rod|screw_thread',
 'gear': r'(?<![a-z])gears?(?![a-z])|[A-Z]\w*Gear\b|\bGear\b|involute|sprocket|Sprocket|\brack\(',
 'joint': r'Joint\(|RigidJoint|RevoluteJoint|LinearJoint|CylindricalJoint|BallJoint|\.constrain\(|Assembly\(|Mate\(|mate\(|hinge|Hinge|knuckle',
 'sketch': r'Sketch\(|BuildSketch|\.sketch\(|polygon\(|\.polyline\(|lineTo\(',
 'text': r'\btext\(|Text\(',
}
OPS_RE = {k: re.compile(v) for k, v in OPS.items()}
FLAGS = ['hole', 'thread', 'gear', 'joint']

CATS = [
 ('gear', r'gear|sprocket|rack|worm|pinion|involute'), ('thread/fastener', r'screw|bolt|nut\b|washer|thread|rivet|fastener|insert'),
 ('bearing', r'bearing|bushing'), ('hinge', r'hinge|knuckle'), ('enclosure/box', r'enclosure|box|case|housing|lid'),
 ('bracket/mount', r'bracket|mount|holder|clamp|stand|support'), ('pulley/belt', r'pulley|belt|idler|gt2'),
 ('shaft/coupling', r'shaft|coupl|axle|spline'), ('pipe/flange', r'pipe|flange|tube|fitting|elbow'),
 ('spring/clip', r'spring|clip|snap|latch|buckle'), ('knob/handle', r'knob|handle|grip|lever'), ('wheel', r'wheel|tire|caster'),
 ('motor/electronics', r'motor|stepper|nema|pcb|servo|fan|arduino|raspberry'), ('profile/extrusion', r'profile|2020|t-?slot|aluminium|aluminum|extrusion'),
 ('container/jar', r'jar|bottle|cup|vase|container'), ('tool', r'wrench|spanner|tool|jig|fixture'), ('robot/linkage', r'robot|gripper|arm|linkage|link\b|cam\b'),
 ('gridfinity/storage', r'gridfinity|drawer|bin|organizer|organiser'),
]
CATS_RE = [(c, re.compile(p, re.I)) for c, p in CATS]

def category(text):
    for c, rx in CATS_RE:
        if rx.search(text):
            return c
    return 'other'

def code_feats(code):
    return {k: len(rx.findall(code)) for k, rx in OPS_RE.items()}

NUM = re.compile(r'-?\d+\.\d+|-?\d+')
def round_key(code):
    def r(m):
        v = float(m.group())
        return '0' if v == 0 else f'{v:.2g}'
    return hashlib.md5(NUM.sub(r, re.sub(r'\s+', ' ', code)).encode()).hexdigest()[:16]

def family_key(code):
    return hashlib.md5(NUM.sub('N', re.sub(r'\s+', ' ', code)).encode()).hexdigest()[:16]

def doc_head(code, lang):
    """Comments, docstrings and module/def names: the human part of a program."""
    out = []
    if lang == 'py':
        m = re.search(r'^\s*(?:"""|\'\'\')(.*?)(?:"""|\'\'\')', code, re.S)
        if m: out.append(m.group(1)[:400])
        out += re.findall(r'^\s*#\s?(.+)$', code, re.M)[:12]
        out += re.findall(r'^\s*(?:def|class)\s+(\w+)', code, re.M)[:20]
    else:
        out += re.findall(r'^\s*//\s?(.+)$', code, re.M)[:12]
        out += re.findall(r'^\s*(?:module|function)\s+(\w+)', code, re.M)[:25]
    return ' '.join(out)[:900]

def words(s):
    return re.sub(r'[_\-/.]+', ' ', s)

rows = []          # dicts
gencad_code = {}   # row id -> inline code (GenCAD rows only)
seen_round = {}

def add(row, code=None):
    if code is not None:
        if BANNED.search(code):
            return
        k = round_key(code)
        if k in seen_round:      # near-identical (numbers equal to 2 sig. digits): keep first
            return
        seen_round[k] = 1
        row['family'] = family_key(code)
    rows.append(row)

def complexity(f):
    return sum(1 for k in ['extrude', 'revolve', 'loft', 'sweep', 'fillet', 'chamfer', 'shell', 'hole', 'pattern', 'mirror', 'spline', 'helix', 'thread', 'gear', 'joint'] if f.get(k))

# ---------- A: code libraries and GitHub repos ----------
def lib_name(path):
    p = path.split('/raw/')[1].split('/')
    if p[0] == 'gh':
        return p[1], p[2]
    return p[0], p[1]

def scan_code_tree(base, licence, status, src):
    n = 0
    for path in glob.glob(base + '/**/*', recursive=True):
        ext = path.rsplit('.', 1)[-1].lower() if '.' in os.path.basename(path) else ''
        if ext not in ('py', 'scad', 'fcmacro') or not os.path.isfile(path):
            continue
        try:
            if os.path.getsize(path) > 400_000: continue
            code = open(path, encoding='utf-8', errors='replace').read()
        except OSError:
            continue
        lang = 'scad' if ext == 'scad' else 'py'
        if lang == 'py' and not re.search(r'cadquery|build123d|import\s+Part\b|FreeCAD|ocp|OCC\.', code):
            continue
        if lang == 'scad' and not re.search(r'\b(cube|cylinder|sphere|polygon|linear_extrude|rotate_extrude|polyhedron)\s*\(', code):
            continue
        f = code_feats(code)
        rel = path.split(base)[1]
        name = os.path.splitext(os.path.basename(path))[0]
        dh = doc_head(code, lang)
        fmt = {'py': 'build123d' if 'build123d' in code else 'freecad' if 'FreeCAD' in code else 'cadquery', 'scad': 'openscad'}[lang]
        add(dict(id=f'{src}:{rel}', source=src, licence=licence, status=status, format=fmt, kind='assembly' if f['joint'] else 'part',
                 name=name, path=path, text=f'{words(name)} {words(rel)} {dh}', cat=category(name + ' ' + rel + ' ' + dh),
                 feats=f, prior=1.0 if status != 'study_only' else 0.85, bbox=None), code)
        n += 1
    return n

def repo_licence(d):
    for f in glob.glob(d + '/LICEN[CS]E*') + glob.glob(d + '/COPYING*'):
        if not os.path.isfile(f): continue
        t = open(f, errors='replace').read(3000)
        for pat, lic in [(r'Apache License', 'Apache-2.0'), (r'MIT License|Permission is hereby granted, free of charge', 'MIT'),
                         (r'GNU LESSER', 'LGPL'), (r'GNU AFFERO', 'AGPL-3.0'), (r'GNU GENERAL PUBLIC LICENSE', 'GPL'),
                         (r'BSD', 'BSD'), (r'CC0|Creative Commons Zero', 'CC0-1.0'), (r'Unlicense|unlicense\.org', 'Unlicense'),
                         (r'Mozilla Public', 'MPL-2.0'), (r'NonCommercial|Non-Commercial', 'CC-BY-NC'), (r'Attribution-ShareAlike', 'CC-BY-SA'),
                         (r'Creative Commons Attribution', 'CC-BY')]:
            if re.search(pat, t):
                return lic
        return 'see LICENSE'
    return 'none (all rights reserved)'

t0 = time.time()
cnt = {}
for d in sorted(glob.glob(R + '/ship/*') + ([] if PACK else glob.glob(R + '/copyleft/*'))):
    b = os.path.basename(d)
    key = b.split('_', 1)[-1] if '_' in b else b
    key = key.split('__')[-1]
    if key in LIC:
        lic, st = LIC[key]
        cnt[key] = scan_code_tree(d, lic, st, key)
gh_meta = {k: v for v, k, *_ in json.load(open(L + '/research/gh_pick.json'))} if os.path.exists(L + '/research/gh_pick.json') else {}
ngh = 0
for cls in (('ship',) if PACK else ('ship', 'copyleft', 'study_only')):
    for d in sorted(glob.glob(f'{R}/gh/{cls}/*')):
        repo = os.path.basename(d).replace('__', '/', 1)
        if BANNED.search(repo):
            continue
        lic = repo_licence(d)
        if PACK and any(BANNED.search(open(f, errors='replace').read()) for f in glob.glob(d + '/README*') if os.path.isfile(f)):
            continue   # a repo that names the excluded project stays out of the pack entirely
        if PACK:
            # the GitHub licence key and the LICENSE text must agree on a permissive licence
            key = GH_ALLOW.get(GH_KEY.get(repo, ''))
            if not key or lic not in TEXT_OK or not key.startswith(lic):
                continue
            lic = key
        ngh += scan_code_tree(d, lic, cls, 'gh:' + repo)
cnt['github'] = ngh
print('code libs', cnt, round(time.time() - t0, 1), 's', flush=True)

# ---------- B: CAD-Recode (CC-BY-NC-4.0) ----------
if not PACK:
    n = 0
    for path in glob.glob(R + '/study_only/cad_recode/**/*.py', recursive=True):
        code = open(path, errors='replace').read()
        f = code_feats(code)
        rel = path.split('cad_recode/')[1]
        add(dict(id='cad_recode:' + rel, source='cad_recode', licence='CC-BY-NC-4.0', status='study_only', format='cadquery', kind='part',
                 name='cad-recode ' + rel, path=path, text='procedural cadquery part ' + ' '.join(k for k, v in f.items() if v), cat='other',
                 feats=f, prior=0.3, bbox=None), code)
        n += 1
    print('cad_recode', n, flush=True)

# ---------- C: Text-to-CadQuery (DeepCAD shapes; no licence stated, Text2CAD CC-BY-NC-SA) ----------
if not PACK:
    deepcad_have = set()
    n = 0
    for path in glob.glob(R + '/study_only/text2cadquery/CQ/*/*.py'):
        code = open(path, errors='replace').read()
        f = code_feats(code)
        did = path.split('/CQ/')[1][:-3]
        deepcad_have.add(did.split('/')[1])
        add(dict(id='t2cq:' + did, source='text_to_cadquery', licence='unstated; from Text2CAD CC-BY-NC-SA-4.0', status='study_only', format='cadquery',
                 kind='part', name='deepcad ' + did, path=path, text='deepcad cadquery part ' + doc_head(code, 'py') + ' ' + ' '.join(k for k, v in f.items() if v),
                 cat='other', feats=f, prior=0.3, bbox=None), code)
        n += 1
    print('text2cadquery', n, flush=True)

# ---------- D: GenCAD-Code (only DeepCAD ids not already present) ----------
if not PACK:
    gencad_code = {}
    try:
        import pyarrow.parquet as pq
        n = 0
        for f_ in sorted(glob.glob(R + '/study_only/gencad_code/data/*.parquet')):
            t = pq.read_table(f_, columns=['deepcad_id', 'cadquery'])
            for did, code in zip(t.column('deepcad_id').to_pylist(), t.column('cadquery').to_pylist()):
                short = did.split('/')[-1]
                if short in deepcad_have or not code:
                    continue
                deepcad_have.add(short)
                f = code_feats(code)
                rid = 'gencad:' + did
                before = len(rows)
                add(dict(id=rid, source='gencad_code', licence='unstated (DeepCAD/Onshape derived)', status='study_only', format='cadquery', kind='part',
                         name='deepcad ' + did, path=f_ + '#' + did, text='deepcad cadquery part ' + ' '.join(k for k, v in f.items() if v), cat='other',
                         feats=f, prior=0.3, bbox=None), code)
                if len(rows) > before:
                    gencad_code[rid] = code[:4000]
                n += 1
        print('gencad (new ids)', n, flush=True)
    except Exception as e:
        print('gencad skipped', e)

# ---------- E: DeepCAD JSON: stats only for ids not covered (read from tar in memory) ----------
if not PACK:
    try:
        n = 0
        outer = tarfile.open(R + '/study_only/deepcad/data.tar')
        inner = tarfile.open(fileobj=outer.extractfile('data/cad_json.tar.gz'), mode='r|gz')
        for m in inner:
            if not m.isfile() or not m.name.endswith('.json'):
                continue
            did = os.path.basename(m.name)[:-5]
            if did in deepcad_have:
                continue
            d = json.load(inner.extractfile(m))
            seq = d.get('sequence', [])
            ext = sum(1 for s in seq if s.get('type') == 'ExtrudeFeature')
            bb = (d.get('properties') or {}).get('bounding_box') or {}
            bbox = None
            if bb:
                a, b = bb.get('min_point', {}), bb.get('max_point', {})
                bbox = [b.get(k, 0) - a.get(k, 0) for k in 'xyz']
            f = dict.fromkeys(OPS, 0); f['extrude'] = ext; f['sketch'] = len(seq) - ext
            rows.append(dict(id='deepcad:' + m.name.split('cad_json/')[-1], source='deepcad', licence='unstated (Onshape public docs); code MIT', status='study_only',
                             format='deepcad-json', kind='part', name='deepcad ' + did, path=R + '/study_only/deepcad/data.tar#' + m.name,
                             text=f'deepcad sketch extrude sequence {ext} extrudes', cat='other', feats=f, prior=0.15, bbox=bbox, family=None))
            n += 1
        print('deepcad json (uncovered ids)', n, flush=True)
    except Exception as e:
        print('deepcad skipped', e)

# ---------- F: STEP files (FreeCAD library CC-BY-3.0, NIST public) ----------
ENT = {'cyl': 'CYLINDRICAL_SURFACE', 'plane': 'PLANE(', 'cone': 'CONICAL_SURFACE', 'torus': 'TOROIDAL_SURFACE', 'bspline': 'B_SPLINE_SURFACE',
       'face': 'ADVANCED_FACE', 'product': 'PRODUCT(', 'nauo': 'NEXT_ASSEMBLY_USAGE_OCCURRENCE'}
PT = re.compile(r"CARTESIAN_POINT\s*\(\s*'[^']*'\s*,\s*\(\s*([-\d.E+]+)\s*,\s*([-\d.E+]+)\s*,\s*([-\d.E+]+)", re.I)

def step_feats(path):
    t = open(path, errors='replace').read(30_000_000)
    c = {k: t.count(v) for k, v in ENT.items()}
    pts = np.array([[float(x) for x in m] for m in PT.findall(t)[:200000]] or [[0, 0, 0]])
    bbox = (pts.max(0) - pts.min(0)).round(2).tolist()
    names = re.findall(r"PRODUCT\s*\(\s*'([^']*)'", t)[:6]
    return c, bbox, names

for base, src, lic, st in [(R + '/ship/FreeCAD__FreeCAD-library', 'freecad_library', 'CC-BY-3.0', 'ship'), (R + '/ship/nist/x', 'nist_pmi', 'NIST: no restrictions', 'ship')][:1 if PACK else 2]:
    n = 0
    for path in glob.glob(base + '/**/*', recursive=True):
        if not re.search(r'\.(step|stp)$', path, re.I):
            continue
        try:
            c, bbox, names = step_feats(path)
        except Exception:
            continue
        rel = path.split(base)[1]
        f = dict.fromkeys(OPS, 0)
        f['hole'] = c['cyl']; f['fillet'] = c['torus']; f['spline'] = c['bspline']
        f['thread'] = 1 if re.search(r'thread|screw|bolt', rel, re.I) else 0
        f['gear'] = 1 if re.search(r'gear|sprocket|pulley', rel, re.I) else 0
        f['joint'] = c['nauo']
        add(dict(id=f'{src}:{rel}', source=src, licence=lic, status=st, format='step', kind='assembly' if c['nauo'] else 'part', name=os.path.basename(rel),
                 path=path, text=f"{words(rel)} {' '.join(names)} faces {c['face']} cylinders {c['cyl']}", cat=category(rel + ' ' + ' '.join(names)), feats=f,
                 prior=0.9, bbox=bbox, faces=c['face']))
        n += 1
    print(src, n, flush=True)

# ---------- G: AutoMate assemblies (CC0) ----------
MATE_T = ['FASTENED', 'REVOLUTE', 'SLIDER', 'CYLINDRICAL', 'PLANAR', 'BALL', 'PIN_SLOT', 'PARALLEL']
try:
    import pyarrow.parquet as pq
    A = pq.read_table(R + '/ship/automate/assemblies.parquet').to_pylist()
    keep = {a['assemblyId']: a for a in A if (a['n_mates'] or 0) >= 2 and (a['n_parts'] or 0) >= 2}
    z = zipfile.ZipFile(R + '/ship/automate/assemblies.zip')
    n = 0
    for aid, a in keep.items():
        try:
            d = json.loads(z.read(f'assemblies/{aid}.json'))
        except KeyError:
            continue
        mt = {}
        for m in d.get('mates', []):
            mt[m.get('mateType')] = mt.get(m.get('mateType'), 0) + 1
        rel = [r.get('relationType') for r in d.get('mateRelations', [])]
        f = dict.fromkeys(OPS, 0)
        f['joint'] = sum(v for k, v in mt.items() if k != 'FASTENED')
        f['gear'] = sum(1 for r in rel if r in ('GEAR', 'RACK_AND_PINION'))
        f['thread'] = sum(1 for r in rel if r == 'SCREW')
        mates = ' '.join(f'{k.lower()} {v}' for k, v in sorted(mt.items()))
        rows.append(dict(id='automate:' + aid, source='automate', licence='CC0-1.0', status='ship', format='onshape-assembly-json', kind='assembly',
                         name=f"onshape assembly {a['n_parts']} parts", path=R + '/ship/automate/assemblies.zip#assemblies/' + aid + '.json',
                         text=f"assembly {a['n_parts']} parts {a['n_mates']} mates {mates} relations {' '.join(r.lower() for r in rel if r)}",
                         cat='gear' if f['gear'] else 'robot/linkage' if f['joint'] >= 3 else 'other', feats=f, prior=0.5, bbox=None,
                         mates=mt, relations=rel, n_parts=a['n_parts'], family=None))
        n += 1
    print('automate', n, 'of', len(A), flush=True)
except Exception as e:
    print('automate skipped', e)

# ---------- H: Fusion 360 Gallery joints (NC research) ----------
if not PACK:
    n = 0
    jf = R + '/study_only/f360_joint/joint_sets.jsonl'
    if os.path.exists(jf):
        for line in open(jf):
            d = json.loads(line)
            types = sorted({(j['type'] or '').replace('JointType', '') for j in d['joints']})
            f = dict.fromkeys(OPS, 0)
            f['joint'] = sum(1 for t in types if t != 'Rigid'); f['hole'] = len(d['holes'])
            surf = sorted({s for j in d['joints'] for s in (j['s1'], j['s2']) if s})
            rows.append(dict(id='f360j:' + d['id'], source='f360_joint', licence='Fusion 360 Gallery Dataset License (non-commercial research)', status='study_only',
                             format='f360-joint-json', kind='assembly', name=f"joint {'/'.join(types)} {d['b1']}+{d['b2']}", path=jf + '#' + d['id'],
                             text=f"joint pair {' '.join(types).lower()} joint on {' '.join(s.replace('SurfaceType','').lower() for s in surf)} holes {len(d['holes'])}",
                             cat='hinge' if 'Revolute' in types else 'other', feats=f, prior=0.4, bbox=None, joint=d, family=None))
            n += 1
    print('f360_joint', n, flush=True)

# ---------- write ----------
if PACK:
    bad = [r['id'] for r in rows if r['status'] != 'ship' or r['licence'] not in ALLOW or BANNED.search(r['id'] + r['path'])]
    assert not bad, bad[:3]
    for r in rows:
        r['path'] = os.path.relpath(r['path'].split('#')[0], L) + ('#' + r['path'].split('#', 1)[1] if '#' in r['path'] else '')
print('total rows', len(rows), round(time.time() - t0, 1), 's', flush=True)
OPK = list(OPS)
db = OUT + '/index.sqlite'
if os.path.exists(db): os.remove(db)
con = sqlite3.connect(db)
con.execute('create table m (i integer primary key, id text, source text, licence text, status text, format text, kind text, name text, path text, cat text, '
            'family text, complexity int, prior real, bbox text, feats text, extra text, code text)')
for i, r in enumerate(rows):
    extra = {k: r[k] for k in ('mates', 'relations', 'n_parts', 'joint', 'faces') if k in r}
    con.execute('insert into m values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (i, r['id'], r['source'], r['licence'], r['status'], r['format'], r['kind'], r['name'], r['path'], r['cat'], r.get('family'),
                 complexity(r['feats']), r['prior'], json.dumps(r['bbox']), json.dumps(r['feats']), json.dumps(extra), gencad_code.get(r['id'])))
con.execute("create virtual table fts using fts5(text, content='', tokenize='porter')")
con.executemany('insert into fts(rowid, text) values (?,?)', ((i, r['name'] + ' ' + r['cat'] + ' ' + r['text']) for i, r in enumerate(rows)))
con.execute('create index mi on m(id)')
con.commit()

# signatures: log op counts + flags + bbox ratios + kind
sig = np.zeros((len(rows), len(OPK) + 4), np.float32)
for i, r in enumerate(rows):
    sig[i, :len(OPK)] = [math.log1p(r['feats'].get(k, 0)) for k in OPK]
    b = r['bbox']
    if b and max(b) > 0:
        s = sorted(b, reverse=True)
        sig[i, len(OPK)] = s[1] / s[0]; sig[i, len(OPK) + 1] = s[2] / s[0]
    sig[i, len(OPK) + 2] = 1 if r['kind'] == 'assembly' else 0
    sig[i, len(OPK) + 3] = complexity(r['feats']) / 15
np.save(OUT + '/sig.f32.npy', sig)

from model2vec import StaticModel
m = StaticModel.from_pretrained(L + '/models/potion-base-8M')
texts = [(r['name'] + ' ' + r['cat'] + ' ' + r['text'])[:1500] for r in rows]
E = m.encode(texts, batch_size=4096, show_progress_bar=False).astype(np.float32)
E /= np.linalg.norm(E, axis=1, keepdims=True) + 1e-9
np.save(OUT + '/emb.f16.npy', E.astype(np.float16))
json.dump(OPK + ['bbox_mid', 'bbox_min', 'assembly', 'complexity'], open(OUT + '/sig_cols.json', 'w'))

import pyarrow as pa, pyarrow.parquet as pq
cols = {k: [r.get(k) for r in rows] for k in ('id', 'source', 'licence', 'status', 'format', 'kind', 'name', 'path', 'cat', 'family')}
cols['complexity'] = [complexity(r['feats']) for r in rows]
for k in OPK: cols['op_' + k] = [r['feats'].get(k, 0) for r in rows]
cols['bbox'] = [json.dumps(r['bbox']) if r['bbox'] else None for r in rows]
pq.write_table(pa.table(cols), OUT + '/index.parquet')
print('done', round(time.time() - t0, 1), 's')
