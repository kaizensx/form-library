import json,glob,os,sys
R=os.path.expanduser('~/FORM-library/raw/study_only/f360_joint')
out=open(R+'/joint_sets.jsonl','w'); n=0
for f in sorted(glob.glob(R+'/j1.0.0/joint/joint_set_*.json')):
    try: d=json.load(open(f))
    except Exception: continue
    js=[]
    for j in d.get('joints',[]):
        m=j.get('joint_motion',{}); g1=j.get('geometry_or_origin_one',{}); g2=j.get('geometry_or_origin_two',{})
        js.append(dict(name=j.get('name'),type=m.get('joint_type'),axis=m.get('rotation_axis') or m.get('slide_direction'),
          g1=g1.get('geometry_type'),s1=(g1.get('entity_one') or {}).get('surface_type'),g2=g2.get('geometry_type'),s2=(g2.get('entity_one') or {}).get('surface_type'),
          offset=(j.get('offset') or {}).get('value'),flip=j.get('is_flipped')))
    holes=d.get('holes') or []
    out.write(json.dumps(dict(id=os.path.basename(f)[:-5],b1=d.get('body_one'),b2=d.get('body_two'),joints=js,n_contacts=len(d.get('contacts') or []),
      holes=[dict(t=h.get('type'),d=h.get('diameter'),depth=h.get('depth')) for h in holes][:20]))+'\n'); n+=1
print(n)
