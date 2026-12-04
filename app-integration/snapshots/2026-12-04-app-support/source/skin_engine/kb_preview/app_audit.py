"""Repeatable existing-app boundary journeys; public products + synthetic observations.
python -m skin_engine.kb_preview.app_audit --output <directory>
No external requests; store is temporary unless the UI server is used separately.
"""
import argparse,json,tempfile
from pathlib import Path
from .app_bridge import AppBridge,canonical
from .app_store import DevelopmentStore,Unauthorized
IDS=['CLN-0001','official-lead-celimax-52','official-lead-celimax-65']
def portfolio(bridge):
 return {'version':'1.2.0','products':[{'id':i,'name':bridge.engine.catalog[i]['name'],'brand':'','option':'','evidence_status':'review_required','match_source':'catalog','frequency':'7','depletion_status':'not_tracking','source_url':None,'provenance_hash':None} for i in IDS],'periods':{'am':IDS,'pm':IDS[:2]}}
def run(directory):
 directory=Path(directory);directory.mkdir(parents=True,exist_ok=True);bridge=AppBridge();steps=[]
 with tempfile.TemporaryDirectory(prefix='poppy-kb-app-audit-') as temporary:
  store=DevelopmentStore(temporary,bridge);token=store.login('developer-a')['token']
  store.call(token,'portfolio/save',{'portfolio':portfolio(bridge),'expectedRevision':0})
  d=store.call(token,'onboarding/draft',{});assert not bridge.confirmed(d)
  d=store.call(token,'onboarding/confirm',{'input':d})
  def capture(name,changes=None):
   nonlocal d
   r=store.call(token,'onboarding/answer' if changes else 'onboarding/evaluate',{'input':d,**({'changes':changes} if changes else {})});d=r['input']
   steps.append({'name':name,'input':d,'result':r});return r
  normal=capture('normal',{'context.discomfort':'none','context.concern':'none','context.goal':'review'})
  dry=capture('dryness',{'context.concern':'dryness'})
  assert len(dry['questions'])>len(normal['questions'])
  kept=capture('comfortable_existing_product',{'observations.r2~morning.skin.dryness':'none','observations.r2~morning.moisturizing.comfort':'comfortable'})
  assert any(r['card_id']=='B-M02' and r['comparison_status']=='aligned' for r in kept['results'])
  changed=capture('persistent_dryness_and_reduced_amount',{'observations.r2~morning.skin.dryness':'persistent','observations.r2~morning.dose.proxy_amount':'reduced_all_products'})
  assert any(r['card_id']=='B-M02' and r['comparison_status']=='difference' for r in changed['results'])
  sun=capture('outdoor_dependency',{'observations.r3~morning.sun.outdoor_time':'prolonged'})
  assert any(q['path'].endswith('sun.reapplication') for q in sun['questions'])
  sun=capture('sun_reapplication_difference',{'observations.r3~morning.sun.reapplication':'none'})
  assert any(r['card_id']=='B-P03' and r['comparison_status']=='difference' for r in sun['results'])
  r=capture('changed_context_removes_question',{'observations.r3~morning.sun.outdoor_time':'none'})
  assert not any(q['path'].endswith('sun.reapplication') for q in r['questions'])
  r=capture('skip_and_conflict',{'observations.r1~morning.method.water_temperature':'conflicting','observations.r2~evening.skin.dryness':'skipped'})
  assert any(x['card_id']=='B-C01' and x['comparison_status']=='conflicting' for x in r['results'])
  assert not any(q['path']=='observations.r2~evening.skin.dryness' for q in r['questions'])
  r=capture('individual_instruction',{'uses.r2~morning.instruction':'individual_plan'})
  assert any(x['card_id']=='B-M02' and x['comparison_status']=='exception' for x in r['results'])
  r=capture('current_discomfort',{'context.discomfort':'current','context.goal':'comfort'})
  assert any(q['path'].endswith('.discomfort') for q in r['questions'])
  def failed(packet):raise TimeoutError()
  store.agent_transport=failed;r=capture('model_failure');assert r['agent']['mode']=='code_fallback'
  store.agent_transport=None
  saved=store.call(token,'records/save',{'input':d});old=store.call(token,'records/read',{'id':saved['id']})
  d=store.call(token,'records/resume',{'id':saved['id']});r=capture('reopen_edit',{'context.goal':'review'})
  assert store.call(token,'records/read',{'id':saved['id']})==old
  other=store.login('developer-b')['token'];assert store.call(other,'records/list',{})==[]
  try:store.call(other,'records/read',{'id':saved['id']});raise AssertionError('Cross-account leak')
  except Unauthorized:pass
  summary={'status':'local_execution_pass','scope':'actual_product_snapshots_synthetic_users','steps':len(steps),'production_changes':0,'external_calls':0,'actual_llm_validated':False,'save_reopen_immutable':True,'cross_account_isolated':True,'cases':[{'name':s['name'],'questions':len(s['result']['questions']),'axes':sorted(set(x['axis'] for x in s['result']['axis_trace'])),'statuses':{cid:sorted(set(x['comparison_status'] for x in s['result']['results'] if x['card_id']==cid)) for cid in ('B-C01','B-M01','B-M02','B-P01','B-P03')},'guidance':s['result']['guidance']} for s in steps]}
 (directory/'journeys.json').write_text(json.dumps(steps,ensure_ascii=False,indent=2));(directory/'journey-summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2));return summary
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--output',required=True);a=p.parse_args();result=run(a.output);print(json.dumps({k:v for k,v in result.items() if k!='cases'},ensure_ascii=False))
