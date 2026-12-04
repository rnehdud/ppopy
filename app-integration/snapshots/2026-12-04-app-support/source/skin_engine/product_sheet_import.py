"""Read-only multi-sheet preparation; local immutable staging only, never publishes.

Raw observations, product identities, formula observations and offers remain separate.
No network client or operational database adapter is imported by this module.
"""
from __future__ import annotations
import argparse
from collections import Counter, defaultdict
from copy import deepcopy
from datetime import datetime, timedelta
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import unicodedata
from urllib.parse import urlsplit, parse_qsl, urlencode, unquote
from .kb_preview.products import extract, normalize
from .kb_preview.evidence_pipeline import registry, validate_extraction, validate_registry

ROOT=Path(__file__).resolve().parents[1]
CONFIG=ROOT/'skin_engine/config/product_sheet_import.json'
def digest(x):return hashlib.sha256(json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
def read(path):return json.loads(Path(path).read_text())
def policy():
 p=read(CONFIG)
 if p['production_enabled'] is not False:raise ValueError('development policy required')
 return p

def text(v):return '' if v is None else str(v).strip()
def present(v,p=None):return v is not None and text(v) not in (p or policy())['unknown_values']
def date(v):
 if isinstance(v,(int,float)) and not isinstance(v,bool):
  try:return (datetime(1899,12,30)+timedelta(days=v)).isoformat()
  except (OverflowError,ValueError):return None
 s=text(v)
 try:return datetime.fromisoformat(s.replace('Z','+00:00')).isoformat() if s else None
 except ValueError:return None

def web_url(v):
 try:
  u=urlsplit(text(v));return u.scheme in ('http','https') and bool(u.hostname)
 except ValueError:return False

def source_state(value,has_value=True,note='',p=None):
 p=p or policy();s=text(value);notes=s+' '+text(note)
 if any(x in notes for x in p['conflict_terms']):return 'conflicting'
 if not has_value or s in p['unknown_values']:return 'unknown'
 if any(x in notes for x in p['pending_terms']):return 'additional_check_required'
 return 'verified_as_reported' if s in p['verified_source_states'] else 'additional_check_required'

def row_records(snapshot,tab):
 table=snapshot['tabs'].get(tab)
 if table is None:return []
 values=table['values']
 if not values:return []
 headers=values[0]
 if any(not h for h in headers) or len(headers)!=len(set(headers)):raise ValueError('Invalid/duplicate header: '+tab)
 out=[]
 for number,row in enumerate(values[1:],2):
  if not any(v is not None and v!='' for v in row):continue
  out.append({'data':{h:row[i] if i<len(row) else None for i,h in enumerate(headers)},'unheaded_cells':[{'column_1based':i+1,'value':v} for i,v in enumerate(row) if i>=len(headers) and v is not None and v!=''],'ref':{'sheet_id':snapshot['source_id'],'tab':tab,'row':number,'range':table.get('range'),'snapshot_sha256':digest(snapshot)}})
 return out

def observation(value,refs,state='known',**extra):
 return dict(value=value,state=state,source='catalog_record',reference=json.dumps(refs,ensure_ascii=False,sort_keys=True),**extra)

def canonical_url(value):
 try:
  u=urlsplit(text(value));args=[(k,v) for k,v in parse_qsl(u.query) if k in ('goodsNo','branduid','product_no','productId')]
  return (u.hostname or '').lower()+unquote(u.path).rstrip('/')+('？'+urlencode(sorted(args)) if args else '')
 except ValueError:return ''

def evidence_refs(data,p):
 url=next((text(data[k]) for k in ('제품_전성분근거URL','추가정보근거URL','가격근거URL','근거URL') if data.get(k)),None)
 raw=data.get('근거파일명_위치') or data.get('구성근거파일_위치') or data.get('구성근거파일명_위치') or data.get('구성근거파일_위치')
 paths=[]
 for name in re.split(r'\s*[;|]\s*',text(raw)):
  if not name:continue
  f=Path(name);safe=False
  if f.is_absolute():
   resolved=f.resolve();allowed=[(ROOT/'docs/cleanser_evidence').resolve(),(ROOT/'docs/sunscreen_evidence').resolve(),(ROOT/'docs/skincare_evidence').resolve(),(ROOT/'build/public_fact_pipeline').resolve()]
   safe=any(resolved.is_relative_to(a) for a in allowed)
  item={'recorded_path':name,'available':bool(safe and f.is_file()),'content_reviewed':False}
  if item['available'] and f.stat().st_size<=p['max_local_evidence_bytes']:item['file_sha256']=hashlib.sha256(f.read_bytes()).hexdigest()
  paths.append(item)
 when=data.get('자료확인일') or data.get('추가정보확인일') or data.get('가격확인일') or data.get('확인시각')
 return {'url':url,'url_syntax_valid':web_url(url),'local_files':paths,'observed_date_raw':when,'observed_date_iso':date(when),'live_source_revalidated':False}


def meaningful(row,kind):
 d=row['data'];exclude={'제품ID','판매ID','관측ID','제품명_자동참조','제품명'}
 if kind=='basic':return bool(d.get('제품명') or d.get('전성분원문'))
 return any(v is not None and v!='' for k,v in d.items() if k not in exclude)


def prepare_product(snapshot,pid,basics,linked,reg,p,historical=None):
 key=snapshot['source_id']+':'+pid
 issues=[];b=basics[0]['data'];distinct={digest(x['data']) for x in basics}
 if any(x.get('unheaded_cells') for x in basics):issues.append({'code':'unheaded_source_content','scope':'identity_and_inci','state':'additional_check_required'})
 if len(distinct)>1:issues.append({'code':'duplicate_product_id_divergent_rows','scope':'identity','state':'conflicting'})
 raw_states=[x['data'].get('전성분확인상태') for x in basics]
 states=[source_state(x['data'].get('전성분확인상태'),bool(x['data'].get('전성분원문')),x['data'].get('메모'),p) for x in basics]
 inci={text(x['data'].get('전성분원문')) for x in basics if x['data'].get('전성분원문')}
 state='conflicting' if len(inci)>1 or 'conflicting' in states else ('unknown' if not inci else ('additional_check_required' if len(distinct)>1 or any(s!='verified_as_reported' for s in states) else 'verified_as_reported'))
 note=' '.join(text(x['data'].get(k)) for x in basics for k in ('메모','버전확인상태','追加検討事項','추가검토사항'))
 if any(x in note for x in p['conflict_terms']):state='conflicting'
 history=(historical or {}).get(pid)
 if history and history['basic_row']==b and len(distinct)==1:
  history=deepcopy(history['review'])
  if history['status']=='resolved_non_ingredient_typography_scope':state='additional_check_required'
 else:history=None
 multi=bool(re.search(r'(?:\[(?:1제|2제|본품|리필)\]|(?:^|[;\n])(?:1제|2제|본품|리필|크림|앰플)\s*[:：])', '\n'.join(inci))) or any(x in text(b.get('처방구성유형')) for x in ('2제','복수','다중','키트'))
 if multi:issues.append({'code':'component_scope_unresolved','scope':'inci','state':'additional_check_required'})
 # Features never inherit a source's human-review claim. Checks cover only extraction.
 formula=[];mapped=[];features_by_formula=[]
 for raw in sorted(inci):
  derived=extract(raw,reg);validation=validate_extraction(raw,derived,reg)
  refs=[x['ref'] for x in basics if text(x['data'].get('전성분원문'))==raw]
  dated=any(date(x['data'].get('자료확인일')) for x in basics if text(x['data'].get('전성분원문'))==raw)
  sourced=any(web_url(x['data'].get('제품_전성분근거URL')) for x in basics if text(x['data'].get('전성분원문'))==raw)
  status_text='' if history and history['status']=='resolved_non_ingredient_typography_scope' else ' '.join(map(text,raw_states))
  blocked=state in ('unknown','conflicting') or multi or any(x.get('unheaded_cells') for x in basics) or not validation['passed'] or not sourced or not dated or any(x in note+status_text for x in p['pending_terms'])
  if not sourced or not dated:issues.append({'code':'missing_inci_source_or_date','scope':'inci','state':'unknown'})
  eligible=not blocked
  fid=digest({'product_key':key,'raw':raw,'declared_version':b.get('제품버전표기'),'refs':refs,'registry':digest(reg)})
  formula.append({'id':fid,'product_key':key,'raw':raw,'raw_sha256':derived['raw_sha256'],'token_sequence_sha256':digest([normalize(t) for t in derived['tokens']]),'declared_version_raw':b.get('제품버전표기'),'version_equivalence_confirmed':False,'scope':'source_formula_observation_not_confirmed_marketed_version','source_state':state,'source_state_raw':raw_states,'refs':refs,'extraction':derived,'validation':validation,'feature_eligible':eligible,'component_scope_unresolved':multi,'review':{'actor':'automated_mapper_and_validator','method':'exact_registry_match_and_original_span_check','new_ai_review':False,'human_reviewed':False},'features':{f:{'state':'restricted_source' if blocked else ('detected_in_text' if v['matches'] else 'not_detected_not_absence'),'absence_confirmed':False} for f,v in derived['features'].items()}})
  formula[-1]['id']=digest({k:v for k,v in formula[-1].items() if k!='id'})
  features_by_formula.append((eligible,derived,refs))
 extra=linked.get('사람_추가정보',[]);facts={};coverage=[]
 if len(distinct)==1:
  for f,k in [('product.identity','제품ID'),('product.name','제품명'),('product.manufacturer','화장품제조업자'),('product.version','제품버전표기')]:
   if present(b.get(k),p):facts[f]=observation(b[k],basics[0]['ref'])
 def mapped_field(field,columns):
  values=[(r['data'].get(c),r['ref'],r['data']) for r in extra for c in columns if present(r['data'].get(c),p)]
  unique={text(v) for v,_,_ in values}
  if not values:return
  conflict=len(unique)>1 or any(any(w in text(d.get('메모'))+' '+text(d.get('使用条件確認状態') or d.get('사용조건확인상태')) for w in p['conflict_terms']) for _,_,d in values)
  has_evidence=all(web_url(d.get('추가정보근거URL')) and date(d.get('추가정보확인일')) for _,_,d in values)
  value=values[0][0] if len(unique)==1 else None
  state='conflicting' if conflict else 'known' if has_evidence else 'unknown'
  if field=='product.spf':
   match=re.fullmatch(r'(?:SPF\s*)?(\d+(?:\.\d+)?)\s*(\+)?',text(value),re.I)
   value=float(match[1]) if match else None
   if value is None or not 0<value:state='unknown'
   # + stays in raw evidence and only its lower-bound numeric label is exposed.
  facts[field]=observation(value if state=='known' else None,[ref for _,ref,_ in values],state,raw_values=[v for v,_,_ in values],verification_basis='source_claim_with_url_and_date_not_new_content_review')
 for f,cols in p['kb_fields'].items():mapped_field(f,cols)
 # Raw text is not converted into compliance enums. PA is not silently US broad-spectrum.
 for field in ['product.ph','product.uva','product.water_resistance','product.instructions','product.active_care_roles','product.uv_filter_preference_profile']:
  facts.setdefault(field,observation(None,basics[0]['ref'],'unknown'))
 for feature,field in [('fragrance','product.fragrance'),('essential_oil','product.essential_oils'),('salicylic_acid','product.salicylic_acid_presence')]:
  positive=[(d,refs) for eligible,d,refs in features_by_formula if eligible and d['features'][feature]['matches']]
  if positive and len(formula)==1:facts[field]=observation(True if feature=='salicylic_acid' else 'declared_present',positive[0][1],source_method='automated_exact_mapping')
  else:facts[field]=observation(None,basics[0]['ref'],'conflicting' if state=='conflicting' else 'unknown')
 if facts['product.fragrance']['state']=='known' and facts.get('product.fragrance_label_raw',{}).get('value') in ('무향료','향료 무첨가'):
  facts['product.fragrance']=observation(None,basics[0]['ref'],'conflicting',reason='label_vs_positive_ingredient_mapping')
 # Incomplete AI extraction sheet is retained and never overrides raw ingredients.
 for r in linked.get('AI_전성분추출',[]):
  h=r['data'].get('전성분원문SHA256')
  if h and h not in {f['raw_sha256'] for f in formula}:issues.append({'code':'previous_ai_hash_mismatch','scope':'previous_ai_analysis','state':'conflicting','ref':r['ref']})
 product={'key':key,'source_product_id':pid,'dataset':snapshot['dataset'],'name':b.get('제품명'),'brand':b.get('브랜드'),'product_type_raw':b.get('제품유형'),'routine_stage_candidate':p['stage_types'].get(text(b.get('제품유형'))),'source_classification':snapshot['dataset'],'state':state,'identity_state':'conflicting' if len(distinct)>1 else ('additional_check_required' if not b.get('제품버전표기') else 'source_version_reported'),'raw_rows':{'사람_기본':basics,**linked},'source_evidence':[evidence_refs(x['data'],p) for x in basics],'issues':issues,'kb_facts':facts,'version_assignment':'unconfirmed_source_observations','production_enabled':False}
 # Do not combine old INCI and a different seller/version's labels into one fact set.
 ref_urls={digest(x['ref']):x['data'].get('제품_전성분근거URL') for x in basics}
 ref_urls.update({digest(x['ref']):x['data'].get('추가정보근거URL') for x in extra})
 bundles=defaultdict(dict)
 for field,obs in facts.items():
  refs=json.loads(obs['reference']);refs=refs if isinstance(refs,list) else [refs]
  urls={canonical_url(ref_urls.get(digest(ref))) for ref in refs if ref_urls.get(digest(ref))}
  for url in urls or {'source_unbound'}:bundles[url][field]=deepcopy(obs)
 product['kb_fact_bundles']=[{'source_identity':url,'facts':fs,'version_binding':'single_source_observations_only_not_current_formula_confirmation'} for url,fs in sorted(bundles.items())]
 product['combined_fact_set_authorized']=False
 product['revision_id']=digest(product)
 if history:
  product['historical_field_review']=history
  product['revision_id']=digest({k:v for k,v in product.items() if k!='revision_id'})
 return product,formula


def load_baselines(paths):
 out=[]
 for path in paths:
  d=read(path);source=str(path)
  if 'tabs' in d:
   sid=re.search(r'/d/([^/]+)',d.get('source_url',''));sid=sid[1] if sid else source
   headers=d['tabs']['사람_기본']['values'][0]
   for row in d['tabs']['사람_기본']['values'][1:]:
    r=dict(zip(headers,row))
    if not r.get('제품명'):continue
    out.append({'key':sid+':'+text(r.get('제품ID')),'id':r.get('제품ID'),'name':r['제품명'],'brand':r.get('브랜드'),'raw':text(r.get('전성분원문')),'source_url':r.get('제품_전성분근거URL'),'version':r.get('제품버전표기'),'origin':source,'payload':r})
  else:
   for e in d.get('products',[]):
    r=e.get('product',e)
    if r.get('kind')=='synthetic':continue
    raw=r.get('ingredients') or r.get('resolved_ingredients')
    if not raw:raw=', '.join(x.get('token_raw') or x.get('name_raw','') for x in e.get('ingredients_raw',[]))
    out.append({'key':source+':'+text(r.get('product_id') or r.get('id')),'id':r.get('product_id') or r.get('id'),'name':r.get('name'),'brand':r.get('brand'),'raw':raw if isinstance(raw,str) else json.dumps(raw,ensure_ascii=False),'source_url':r.get('source_url') or r.get('source',{}).get('url'),'version':r.get('ingredient_version_id') or r.get('version'),'origin':source,'payload':e})
 return out


def compare_existing(products,formulas,baselines,reg):
 byname=defaultdict(list);byurl=defaultdict(list);bykey=defaultdict(list)
 for b in baselines:
  byname[normalize(text(b['name']))].append(b);bykey[b['key']].append(b)
  if b.get('source_url'):byurl[canonical_url(b['source_url'])].append(b)
 fs=defaultdict(list)
 for f in formulas:fs[f['product_key']].append(f)
 comparisons=[]
 for product in products:
  # Identical source IDs are stable identities. Name/URL matches are candidates only.
  name=normalize(text(product['name']));candidates={}
  for b in bykey.get(product['key'],[])+byname.get(name,[])+[b for ev in product['source_evidence'] for b in byurl.get(canonical_url(ev.get('url')),[]) if ev.get('url')]:candidates[b['key']]=b
  for b in candidates.values():
   base=extract(b['raw'],reg)['tokens'] if b['raw'] else []
   current=[f['extraction']['tokens'] for f in fs[product['key']]]
   token_equal=bool(base) and any([normalize(t) for t in base]==[normalize(t) for t in seq] for seq in current)
   exact=bool(b['raw']) and any(b['raw']==f['raw'] for f in fs[product['key']])
   same_identity=product['key']==b['key']
   relationship=('existing_source_identity_same_formula_observation' if token_equal else 'existing_source_identity_changed_or_missing_formula') if same_identity else ('duplicate_observation_candidate' if token_equal else 'identity_or_version_conflict_candidate')
   comparisons.append({'incoming':product['key'],'existing':b['key'],'existing_origin':b['origin'],'existing_id':b['id'],'existing_name':b['name'],'relationship':relationship,'exact_raw_equal':exact,'token_sequence_equal':token_equal,'cross_source_identity_auto_merged':False,'version_equivalence_confirmed':False,'existing_payload_sha256':digest(b['payload']),'incoming_formula_observation_ids':[f['id'] for f in fs[product['key']]],'reason':'Same source ID permits stable reference; name, URL or INCI alone never proves option/market/formula-version equivalence'})
 return comparisons


def compile_import(snapshots,baseline_paths=()):
 p=policy();reg=registry();validate_registry(reg)
 historical={}
 old_path=ROOT/'data/kb_preview/cleanser_sheet_snapshot_20261105.json'
 review_path=ROOT/'skin_engine/kb_preview/source_reconciliation_v3.json'
 if old_path.exists() and review_path.exists():
  old=read(old_path);t=old['tabs']['사람_기본'];reviews=read(review_path)
  for row in t['values'][1:]:
   basic={h:row[i] if i<len(row) else None for i,h in enumerate(t['values'][0])};pid=basic.get('제품ID')
   if pid in reviews:historical[pid]={'basic_row':basic,'review':reviews[pid]}
 products=[];formulas=[];offers=[];concentrations=[];issues=[];structures=[];manifests=[]
 for snap in sorted(snapshots,key=lambda s:s['source_id']):
  if snap.get('read_only') is not True or snap.get('source_id')!=p['dataset_ids'].get(snap.get('dataset')):raise ValueError('Unrecognized/read-write snapshot')
  if not snap.get('read_window',{}).get('modified_time_unchanged',True):raise ValueError('Source changed during capture; obtain new snapshot')
  groups=defaultdict(list);indexes={}
  for tab in snap['tabs']:
   records=row_records(snap,tab);indexes[tab]=records;structures.append({'dataset':snap['dataset'],'tab':tab,'headers':snap['tabs'][tab]['values'][0],'rows_including_templates':len(records),'observed_range':snap['tabs'][tab].get('range')})
  for r in indexes.get('사람_기본',[]):
   if not meaningful(r,'basic'):continue
   pid=text(r['data'].get('제품ID'))
   if not pid:issues.append({'code':'missing_product_id','ref':r['ref']});continue
   groups[pid].append(r)
  for pid,rs in sorted(groups.items()):
   linked={tab:[r for r in records if text(r['data'].get('제품ID'))==pid and meaningful(r,'linked')] for tab,records in indexes.items() if tab!='사람_기본'}
   product,fs=prepare_product(snap,pid,rs,linked,reg,p,historical if snap['dataset']=='cleanser' else None);products.append(product);formulas+=fs
  for tab,kind,target in [('사람_판매가격','offer',offers),('성분함량_선택','concentration',concentrations)]:
   for r in indexes.get(tab,[]):
    if not meaningful(r,kind):continue
    data=r['data'];pid=text(data.get('제품ID'));local_id=text(data.get('판매ID' if kind=='offer' else '관측ID'))
    key=snap['source_id']+':'+(local_id or tab+':row:'+str(r['ref']['row']))
    item={'key':key,'record_id':digest({'key':key,'data':data}),'product_key':snap['source_id']+':'+pid,'kind':kind,'raw':data,'ref':r['ref'],'evidence':evidence_refs(data,p),'state':source_state(data.get('구성확인상태' if kind=='offer' else '확인상태'),True,data.get('메모'),p),'issues':[],'production_enabled':False}
    if pid not in groups:item['issues'].append('orphan_product_reference')
    if not local_id:item['issues'].append('missing_local_record_id')
    if kind=='offer':
     count=data.get('동일제품개수');amount=data.get('개당용량');unit=data.get('용량단위')
     # A label such as 150+150+15 is not multiplied into one SKU.
     valid=type(count) in (int,float) and count>0 and type(amount) in (int,float) and amount>0 and unit in ('mL','ml','g') and data.get('구성유형') in ('단품','동일처방묶음') and item['state']=='verified_as_reported'
     item['same_product_total_quantity']=count*amount if valid else None;item['unit']=unit
     if data.get('구성유형') not in ('단품','동일처방묶음'):item['issues'].append('composition_requires_separate_components_or_confirmation')
     if item['same_product_total_quantity'] is None:item['issues'].append('unit_price_not_eligible')
    else:
     # Preserve concentration SUBJECT and component. No active-molecule conversion.
     item['subject_raw']=data.get('함량대상');item['component_raw']=data.get('해당제_구성품명');item['active_molecule_pct']=None
     item['source_converted_pct_raw']=data.get('환산함량_pct');item['conversion_adopted']=False
     item['version_state_raw']=data.get('버전대조상태')
     if source_state(data.get('버전대조상태'),True,p=p)!='verified_as_reported':item['issues'].append('version_match_unconfirmed')
    item['record_id']=digest({k:v for k,v in item.items() if k!='record_id'})
    target.append(item)
  for tab in ('사람_추가정보','AI_전성분추출'):
   for r in indexes.get(tab,[]):
    if meaningful(r,'linked') and text(r['data'].get('제품ID')) not in groups:issues.append({'code':'orphan_linked_row','tab':tab,'ref':r['ref'],'source_product_id':r['data'].get('제품ID')})
  manifests.append({'source_id':snap['source_id'],'dataset':snap['dataset'],'snapshot_sha256':digest(snap),'source_url':snap['source_url'],'captured_at':snap.get('captured_at'),'read_window':snap.get('read_window')})
 for records in (offers,concentrations):
  keys=Counter(x['key'] for x in records)
  for r in records:
   if keys[r['key']]>1:r['issues'].append('duplicate_local_record_id');r['state']='conflicting'
 baselines=load_baselines(baseline_paths)
 comparisons=compare_existing(products,formulas,baselines,reg)
 # Also compare incoming sources without treating those records as an existing release.
 incoming=[{'key':p['key'],'id':p['source_product_id'],'name':p['name'],'brand':p['brand'],'raw':next((f['raw'] for f in formulas if f['product_key']==p['key']),''),'source_url':next((e['url'] for e in p['source_evidence'] if e['url']),None),'origin':'incoming','payload':p} for p in products]
 cross=[x for x in compare_existing(products,formulas,incoming,reg) if x['incoming']!=x['existing']]
 for x in cross:
  if x['incoming']<x['existing']:comparisons.append(x)
 payload={'schema':'ppopy-product-import-dev-1','policy_sha256':digest(p),'registry_sha256':digest(reg),'production_enabled':False,'source_manifests':manifests,'structures':structures,'products':products,'formulas':formulas,'offers':offers,'concentrations':concentrations,'join_issues':issues,'comparisons':comparisons,'baseline_records':len(baselines),'baseline_files':[{ 'path':str(path),'sha256':hashlib.sha256(Path(path).read_bytes()).hexdigest()} for path in baseline_paths]}
 payload['import_id']=digest(payload)
 payload['summary']=summarize(payload)
 return payload


def summarize(data):
 return {'products':len(data['products']),'by_dataset':dict(Counter(x['dataset'] for x in data['products'])),'formula_observations':len(data['formulas']),'offers':len(data['offers']),'concentration_observations':len(data['concentrations']),'ingredient_source_states':dict(Counter(x['state'] for x in data['products'])),'feature_eligible_formula_observations':sum(x['feature_eligible'] for x in data['formulas']),'missing_inci':sum(not any(f['product_key']==p['key'] for f in data['formulas']) for p in data['products']),'join_issues':len(data['join_issues']),'comparison_relationships':dict(Counter(x['relationship'] for x in data['comparisons'])),'offer_issue_counts':dict(Counter(i for x in data['offers'] for i in x['issues'])),'concentration_issue_counts':dict(Counter(i for x in data['concentrations'] for i in x['issues'])),'kb_known_fact_counts':dict(Counter(k for x in data['products'] for k,v in x['kb_facts'].items() if v['state']=='known')),'all_new_human_reviews':0,'all_new_ai_model_reviews':0,'production_enabled':False}


def validate(payload):
 if payload.get('production_enabled') is not False:raise ValueError('production flag')
 original={k:v for k,v in payload.items() if k not in ('import_id','summary')}
 if digest(original)!=payload['import_id']:raise ValueError('import integrity')
 if len({x['key'] for x in payload['products']})!=len(payload['products']):raise ValueError('product key collision')
 if summarize(payload)!=payload['summary']:raise ValueError('summary integrity')
 for f in payload['formulas']:
  if hashlib.sha256(f['raw'].encode()).hexdigest()!=f['raw_sha256']:raise ValueError('raw integrity')
  if f['feature_eligible'] and (f['source_state'] in ('unknown','conflicting') or not f['validation']['passed']):raise ValueError('restricted feature promoted')
 return True


def stage(payload,db_path,dry_run=True):
 """Append immutable observations in a dedicated development DB; no head/publication."""
 validate(payload);root_path=ROOT/policy()['development_root']
 if root_path.is_symlink():raise ValueError('Development root cannot be a symlink')
 root=root_path.resolve();path=Path(db_path).resolve()
 if not path.is_relative_to(root) or path==root or path.is_symlink():raise ValueError('DB must be a dedicated development path')
 existed=path.exists()
 if dry_run and not existed:return {'dry_run':True,'would_create':True,'would_import':payload['import_id'],'writes':0,'would_insert':{'imports':1,'product_revisions':len(payload['products']),'formula_observations':len(payload['formulas']),'offers':len({o['record_id'] for o in payload['offers']}),'concentrations':len({c['record_id'] for c in payload['concentrations']})}}
 if existed:
  check=sqlite3.connect('file:'+str(path)+'?mode=ro',uri=True)
  try:
   if check.execute('SELECT contract FROM dev_import_meta').fetchall()!=[('ppopy-product-import-dev-1',)]:raise ValueError('foreign staging database')
  except sqlite3.DatabaseError as e:raise ValueError('foreign staging database') from e
  finally:check.close()
 if not dry_run:path.parent.mkdir(parents=True,exist_ok=True)
 con=sqlite3.connect('file:'+str(path)+('?mode=ro' if dry_run else '?mode=rwc'),uri=True)
 try:
  if not dry_run:
   con.execute('CREATE TABLE IF NOT EXISTS dev_import_meta (contract TEXT PRIMARY KEY)')
   con.execute('INSERT OR IGNORE INTO dev_import_meta VALUES (?)',('ppopy-product-import-dev-1',))
   for table in ('imports','product_revisions','formula_observations','offers','concentrations'):
    con.execute(f'CREATE TABLE IF NOT EXISTS {table} (id TEXT PRIMARY KEY, payload TEXT NOT NULL)')
  if con.execute('SELECT contract FROM dev_import_meta').fetchall()!=[('ppopy-product-import-dev-1',)]:raise ValueError('foreign staging database')
  manifest={k:payload[k] for k in ('import_id','schema','policy_sha256','registry_sha256','source_manifests','baseline_files','summary')}
  manifest['members']={'product_revisions':[p['revision_id'] for p in payload['products']],'formula_observations':[f['id'] for f in payload['formulas']],'offers':[o['record_id'] for o in payload['offers']],'concentrations':[c['record_id'] for c in payload['concentrations']]}
  records={'imports':[(payload['import_id'],manifest)],'product_revisions':[(p['revision_id'],p) for p in payload['products']],'formula_observations':[(f['id'],f) for f in payload['formulas']],'offers':[(o['record_id'],o) for o in payload['offers']],'concentrations':[(c['record_id'],c) for c in payload['concentrations']]}
  inserted={}
  for table,items in records.items():
   count=0
   for key,obj in items:
    body=json.dumps(obj,ensure_ascii=False,sort_keys=True,separators=(',',':'))
    prior=con.execute(f'SELECT payload FROM {table} WHERE id=?',(key,)).fetchone()
    if prior:
     if prior[0]!=body:raise ValueError('immutable observation collision: '+table)
     continue
    count+=1
    if not dry_run:con.execute(f'INSERT INTO {table} VALUES (?,?)',(key,body))
   inserted[table]=count
  if not dry_run:con.commit()
  return {'dry_run':dry_run,'would_insert' if dry_run else 'inserted':inserted,'writes':0 if dry_run else sum(inserted.values()),'production_enabled':False}
 except Exception:
  if not dry_run:con.rollback()
  raise
 finally:con.close()


def read_staged(db_path,import_id):
 """Read one immutable import's membership; never combine different snapshots."""
 path=Path(db_path).resolve();root=(ROOT/policy()['development_root']).resolve()
 if not path.is_relative_to(root):raise ValueError('dedicated development DB required')
 con=sqlite3.connect('file:'+str(path)+'?mode=ro',uri=True)
 try:
  row=con.execute('SELECT payload FROM imports WHERE id=?',(import_id,)).fetchone()
  if not row:raise ValueError('unknown import')
  manifest=json.loads(row[0]);out={'manifest':manifest}
  if manifest.get('schema')!='ppopy-product-import-dev-1':raise ValueError('foreign import')
  for table,ids in manifest['members'].items():
   if table not in ('product_revisions','formula_observations','offers','concentrations'):raise ValueError('invalid table')
   out[table]=[]
   for key in ids:
    item=con.execute(f'SELECT payload FROM {table} WHERE id=?',(key,)).fetchone()
    if not item:raise ValueError('incomplete import membership')
    obj=json.loads(item[0]);idfield='revision_id' if table=='product_revisions' else 'id' if table=='formula_observations' else 'record_id'
    if obj.get(idfield)!=key or digest({k:v for k,v in obj.items() if k!=idfield})!=key:raise ValueError('immutable record integrity')
    out[table].append(obj)
  return out
 finally:con.close()


def main():
 parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--snapshots',type=Path,nargs='+',required=True);parser.add_argument('--baseline',type=Path,nargs='*',default=[]);parser.add_argument('--output',type=Path,required=True);parser.add_argument('--db',type=Path);parser.add_argument('--apply-dev',action='store_true');a=parser.parse_args()
 if a.apply_dev and not a.db:raise ValueError('--apply-dev requires --db')
 target=a.output.resolve();allowed=[(ROOT/'build/product-sheet-import').resolve(),(ROOT/'docs/launch_evidence/ledger/P3-A05-product-sheet-import-20261109').resolve()]
 if not any(target.is_relative_to(p) for p in allowed):raise ValueError('Output outside dedicated development directories')
 inputs={p.resolve() for p in a.snapshots+a.baseline}
 if target in inputs or target.exists() and target.is_symlink():raise ValueError('Output overlaps input')
 payload=compile_import([read(p) for p in a.snapshots],a.baseline);validate(payload)
 target.parent.mkdir(parents=True,exist_ok=True);target.write_text(json.dumps(payload,ensure_ascii=False,indent=2)+'\n')
 result=stage(payload,a.db,not a.apply_dev) if a.db else {'dry_run':True,'writes':0}
 if a.apply_dev and not a.db:raise ValueError('--apply-dev requires --db')
 print(json.dumps({'import_id':payload['import_id'],'summary':payload['summary'],'staging':result},ensure_ascii=False))
if __name__=='__main__':main()
