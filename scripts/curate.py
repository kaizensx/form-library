"""Pick the most engineered models into ~/FORM-library/curated with notes. Text analysis only, nothing executed."""
import json, os, re, shutil, sqlite3, zipfile
from collections import Counter, defaultdict

L = os.path.expanduser('~/FORM-library')
C = L + '/curated'
for d in ('ship', 'copyleft', 'study_only'):
    shutil.rmtree(f'{C}/{d}', ignore_errors=True); os.makedirs(f'{C}/{d}')
con = sqlite3.connect(L + '/index.sqlite'); con.row_factory = sqlite3.Row

MECH = [('planetary gearset', r'planet|sun_gear|ring_gear|Planetary'), ('worm drive', r'\bworm'), ('bevel gears', r'bevel'),
        ('rack and pinion', r'\brack\b|RackGear|rack_gear'), ('gear train', r'(?<![a-z])gears?(?![a-z])|[A-Z]\w*Gear\b|involute'), ('ratchet/pawl', r'ratchet|pawl'), ('cam/follower', r'\bcam\b|follower'),
        ('threaded joint', r'(?<![\w.])thread(?!ing)|IsoThread|threaded_rod|screw_thread|\bThread\(|metric_screw|\bScrew\('), ('hinge', r'hinge|Hinge|knuckle'), ('snap fit', r'snap_fit|snapfit|snap\b|latch|cantilever_snap'),
        ('slider/linear guide', r'\bslider\b|LinearJoint|linear_rail|\bcarriage\b|PrismaticJoint'), ('bearing seat', r'bearing|Bearing'), ('linkage', r'linkage|crank|rocker|LinkJoint'),
        ('ball joint', r'BallJoint|ball_joint|ball_socket'), ('spring', r'spring|Spring'), ('belt/pulley', r'pulley|belt|GT2'),
        ('press/interference fit', r'press_fit|interference'), ('dovetail/joinery', r'dovetail|joiner|tenon')]
FIT = re.compile(r'\b(\w*(?:clearance|tolerance|tol|gap|fit|play|backlash|slop|interference|allowance|kerf)\w*)\s*[=:]\s*([-\d.]+)', re.I)
STEP = re.compile(r'(\.(?:extrude|revolve|loft|sweep|fillet|chamfer|shell|hole|cboreHole|cskHole|cut|union|intersect|polarArray|rarray|mirror|split|twistExtrude|text)\(|'
                  r'\b(?:extrude|revolve|loft|sweep|fillet|chamfer|offset|split|mirror|make_face|Hole|CounterBoreHole|CounterSinkHole|PolarLocations|GridLocations|'
                  r'linear_extrude|rotate_extrude|hull|minkowski|difference|union|intersection|RigidJoint|RevoluteJoint|LinearJoint|CylindricalJoint|BallJoint|connect_to|constrain|Thread|SpurGear|'
                  r'threaded_rod|spur_gear|rack|hinge)\b)')

def analyse(code, lang):
    steps, seen = [], set()
    for ln in code.splitlines():
        m = STEP.search(ln)
        if m:
            op = m.group(0).strip('.(')
            s = re.sub(r'\s+', ' ', ln.strip())[:90]
            if (op, s[:30]) in seen: continue
            seen.add((op, s[:30])); steps.append(s)
        if len(steps) >= 12: break
    fits = sorted({f'{a}={b}' for a, b in FIT.findall(code) if b not in ('.', '-')})[:10]
    mech = [n for n, p in MECH if len(re.findall(p, code)) >= 2][:4]
    helpers = re.findall(r'^\s*(?:def|class|module|function)\s+(\w+)', code, re.M)
    pats = []
    if re.search(r'Param|params|@dataclass|argparse|\bdef \w+\(.*=', code): pats.append('parameterised builder')
    if re.search(r'Joint|constrain|Assembly|connect_to', code): pats.append('assembly with joints/constraints')
    if re.search(r'Locations|polarArray|rarray|for\s*\(|xcopies|grid_copies', code): pats.append('patterned features')
    if re.search(r'mirror', code): pats.append('mirror symmetry')
    if re.search(r'fillet|chamfer|rounding', code): pats.append('edge treatment')
    if re.search(r'shell|offset', code): pats.append('shelled/offset walls')
    if fits: pats.append('explicit fit/clearance parameters')
    if re.search(r'select|edges\(|faces\(|group_by|sort_by|filter_by', code): pats.append('topological selectors')
    return steps, fits, mech, helpers[:12], pats

def score(r, code):
    f = json.loads(r['feats'])
    s = r['complexity'] * 2 + 3 * bool(f.get('joint')) + 3 * bool(f.get('gear')) + 2 * bool(f.get('thread')) + 1.5 * bool(FIT.search(code))
    s += min(len(code), 12000) / 4000
    if re.search(r'test_|/tests?/|conftest|setup\.py|__init__|handler|server|mcp|/tools?/|dataset|convert|translat|pipeline|eval|benchmark|/docs?/conf|utils?\.py|agent', r['path'], re.I): return -99
    if re.search(r'^import (json|argparse|subprocess|requests|asyncio)|^from (fastapi|flask|mcp)', code, re.M) and not re.search(r'show_object|export|result\s*=|BuildPart', code): return -99
    geo = len(STEP.findall(code)) / max(1, code.count('\n'))
    if geo < 0.02: return -99
    if len(code) < 600: s -= 4
    return s

items, per_repo, fam = [], Counter(), set()
cands = []
q = ("select * from m where format in ('cadquery','build123d','openscad','freecad') and source not in ('cad_recode','text_to_cadquery','gencad_code') "
     "and complexity >= 3")
for r in con.execute(q):
    try: code = open(r['path'], errors='replace').read()
    except OSError: continue
    sc_ = score(r, code)
    if sc_ > -50: cands.append((sc_, dict(r), code))
cands.sort(key=lambda x: -x[0])
for s, r, code in cands:
    repo = r['source']
    if per_repo[repo] >= (12 if r['status'] == 'ship' and '/' not in repo else 6): continue
    if (r['family'] or r['id']) in fam: continue
    fam.add(r['family'] or r['id']); per_repo[repo] += 1
    lang = 'scad' if r['format'] == 'openscad' else 'py'
    steps, fits, mech, helpers, pats = analyse(code, lang)
    rel = re.sub(r'[^\w.+-]+', '_', r['id'])[:150]
    dst = f"{C}/{r['status']}/{rel}"
    shutil.copyfile(r['path'], dst)
    items.append(dict(id=r['id'], name=r['name'], source=r['source'], licence=r['licence'], status=r['status'], format=r['format'], kind=r['kind'],
                      category=r['cat'], file=dst, origin=r['path'], score=round(s, 2), build_steps=steps, fits=fits,
                      mechanism=mech or ['none (single part)'], helpers=helpers, patterns=pats))
    if len(items) >= 760: break

# assemblies without code: AutoMate (CC0) with gear/screw relations or many motion mates, Fusion joints, NIST/FreeCAD STEP
z = zipfile.ZipFile(L + '/raw/ship/automate/assemblies.zip')
am = []
for r in con.execute("select * from m where source='automate'"):
    ex = json.loads(r['extra']); mt = ex.get('mates', {}); rel = [x for x in ex.get('relations', []) if x]
    motion = sum(v for k, v in mt.items() if k != 'FASTENED')
    s = 4 * len(rel) + min(motion, 10) + len(mt)
    if rel or motion >= 4: am.append((s, dict(r), mt, rel))
am.sort(key=lambda x: -x[0])
for s, r, mt, rel in am[:120]:
    dst = f"{C}/ship/{re.sub(r'[^\w.-]+', '_', r['id'])[:120]}.json"
    open(dst, 'wb').write(z.read(r['path'].split('#')[1]))
    mech = sorted({{'GEAR': 'gear train', 'RACK_AND_PINION': 'rack and pinion', 'SCREW': 'lead screw', 'LINEAR': 'linear relation'}.get(x, x.lower()) for x in rel}) or \
           sorted({k.lower() for k in mt if k != 'FASTENED'})
    items.append(dict(id=r['id'], name=r['name'], source='automate', licence='CC0-1.0', status='ship', format='onshape-assembly-json', kind='assembly',
                      category=r['cat'], file=dst, origin=r['path'], score=s,
                      build_steps=[f'{v} x {k} mate' for k, v in sorted(mt.items(), key=lambda x: -x[1])] + [f'relation {x}' for x in rel],
                      fits=[], mechanism=mech, helpers=[], patterns=['mate connector frames (mcfs) define joint axes', 'occurrence transforms give the assembled pose']))
jt = defaultdict(list)
for r in con.execute("select * from m where source='f360_joint'"):
    j = json.loads(r['extra']).get('joint', {}); types = {x['type'] for x in j.get('joints', [])}
    for t in types:
        if t and t != 'RigidJointType': jt[t].append((dict(r), j))
for t, lst in jt.items():
    for r, j in lst[:15]:
        items.append(dict(id=r['id'], name=r['name'], source='f360_joint', licence=r['licence'], status='study_only', format='f360-joint-json', kind='assembly',
                          category=r['cat'], file=r['path'], origin=r['path'], score=5,
                          build_steps=[f"{x['type']} on {x['g1']}/{x['s1']} to {x['g2']}/{x['s2']}, offset {x['offset']}" for x in j['joints']][:6],
                          fits=[f"hole {h['t']} d={h['d']} depth={h['depth']}" for h in j['holes'][:4]], mechanism=[t.replace('JointType', '').lower()],
                          helpers=[], patterns=['joint placed on B-rep face/edge geometry with key point', 'contacts list shows mating faces']))
for r in con.execute("select * from m where source='nist_pmi' or (source='freecad_library' and (kind='assembly' or complexity>=4)) order by source desc, complexity desc limit 80"):
    r = dict(r); f = json.loads(r['feats'])
    items.append(dict(id=r['id'], name=r['name'], source=r['source'], licence=r['licence'], status='ship', format='step', kind=r['kind'], category=r['cat'],
                      file=r['path'], origin=r['path'], score=r['complexity'], build_steps=[f"B-rep: {f['hole']} cylindrical faces, {f['fillet']} toroidal (fillet) faces, {f['spline']} B-spline faces"],
                      fits=['PMI tolerances in AP242 (NIST)'] if r['source'] == 'nist_pmi' else [], mechanism=['assembly'] if r['kind'] == 'assembly' else ['none (single part)'],
                      helpers=[], patterns=['real machined part with GD&T' if r['source'] == 'nist_pmi' else 'catalogue part geometry']))

for it in items:
    it['notes'] = (f"mechanism: {', '.join(it['mechanism'])}; patterns: {', '.join(it['patterns']) or '-'}; fits: {', '.join(it['fits']) or 'none stated'}; "
                   f"steps: {' | '.join(it['build_steps'][:5])}")
json.dump(items, open(C + '/curated.json', 'w'), indent=1)
md = ['# Curated engineered models', '', f'{len(items)} models. Notes are derived from the source text (no code was run): build steps = operations in source order;',
      'fits = variables named clearance/tolerance/gap/fit/play/backlash with their values; mechanism = keyword classification.', '',
      'Status: ship (may ship with notices), copyleft (GPL/LGPL/AGPL terms), study_only (local study only).', '']
for it in sorted(items, key=lambda x: (x['status'], x['category'], x['name'])):
    md.append(f"### {it['name']}  [{it['status']}, {it['licence']}]")
    md.append(f"- source: {it['source']} | {it['format']} | {it['kind']} | {it['category']} | file: `{it['file']}`")
    md.append(f"- mechanism: {', '.join(it['mechanism'])}; patterns: {', '.join(it['patterns']) or '-'}")
    if it['fits']: md.append(f"- fits/clearances: {', '.join(it['fits'])}")
    if it['build_steps']: md.append('- build steps: ' + ' -> '.join(f'`{s}`' for s in it['build_steps'][:8]))
    md.append('')
open(C + '/CURATED.md', 'w').write('\n'.join(md))
print(len(items), Counter(i['status'] for i in items), Counter(m for i in items for m in i['mechanism']).most_common(14))
