import json,sys
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile
from datetime import datetime,timezone
from copy import deepcopy
with TemporaryDirectory() as folder:
 root=Path(folder)
 with ZipFile(sys.argv[1]) as z:
  for n in z.namelist():
   if n.startswith(('skin_engine/','KB/','tools/')) or n in ('public-engine-catalog.json','public-engine-review.json'):z.extract(n,root)
 sys.path.insert(0,folder)
 from skin_engine.kb_preview import member_afa,field_context,recommendation_plan,context_explanations
 from skin_engine.kb_preview.release_catalog import ReleaseCatalogBridge
 from skin_engine.kb_preview.member_afa_public import display_view
 b=ReleaseCatalogBridge.from_package_resources(root)
 products=[next(p for p in b.engine.catalog.values() if role in p['roles']) for role in ('cleanser','moisturizer')]
 def finish(doc):
  seen=[]
  for _ in range(50):
   r=member_afa.assess(b,doc);doc=r['input']
   if not r['questions']:return doc,json.loads(r['afa_display']),seen
   q=r['questions'][0];seen.append(q['path'])
   value='ordinary' if 'ordinary' in q['options'] else 'strong' if q['path'].endswith('|method.friction') else 'skipped'
   doc=member_afa.edit(b,doc,q['path'],value)
  raise AssertionError('no termination')
 cases=[]
 for raw in ['0','1','6','7','unknown','user_does_not_remember','user_refused']:
  items=[dict(id=p['id'],name=p['name'],brand=p['brand'],option='',match_source='catalog',frequency=raw,depletion_status='not_tracking',evidence_status='review_required',source_url=None,provenance_hash=None) for p in products]
  env=dict(revision=1,portfolio=dict(version='1.2.0',products=items,periods=dict(am=[p['id'] for p in products],pm=[])))
  doc=b.edit(b.confirm(b.from_portfolio(env,date_key='2026-11-30')),{'context.discomfort':'none','context.concern':'friction','context.goal':'review'})
  member_afa.begin(doc,datetime(2026,11,30,tzinfo=timezone.utc),'friction',policy_version=member_afa.CARE_ADAPTIVE_VERSION)
  old=deepcopy(doc);recommendation_plan.enable_new_review(doc['afa_review']);field_context.enable(doc,env)
  _,before,seq0=finish(old);final,after,seq1=finish(doc)
  assert seq0==seq1 and before['afa_v5']==after['afa_v5'] and before['behavior_guidance']==after['behavior_guidance']
  assert all(r['frequency']['raw_value']==raw for r in after['recommendation_plan']['context']['routine'])
  assert after['explanation_trace']['calls']==0
  assert json.loads(member_afa.assess(b,final)['afa_display'])==after
  public=display_view(after);assert 'context' in public['recommendation']
  assert 'observed_at' not in json.dumps(public)
  packets,_=context_explanations.envelopes(after['recommendation_plan'])
  assert all(x.packet['context']==after['recommendation_plan']['context'] for x in packets)
  cases.append(dict(raw=raw,questions=len(seq1),packets=len(packets)))
 print(json.dumps(dict(archive=str(Path(sys.argv[1]).name),new_context_cases=cases,judgments_unchanged=True,replay_equal=True,model_calls=0,DB_calls=0),ensure_ascii=False))
