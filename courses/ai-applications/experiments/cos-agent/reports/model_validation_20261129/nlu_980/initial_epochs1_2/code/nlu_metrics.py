"""NLU 정답 비교 지표. 구조·후보 일치 검사이며 의미적 사람 승인이 아니에요."""
import json
from collections import Counter
from beauty_agent.v3_contracts import NLURequest,NLUExtractionResult
from beauty_agent.nlu_schema import load_nlu_whitelist,verify_nlu_extraction
from pathlib import Path
ROOT=Path(__file__).resolve().parent
def canonical(x):return json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(',',':'))
def bag(items,keys):return Counter(canonical({k:x[k] for k in keys}) for x in items)
KEYS={'slot_candidates':['variable_id','value','polarity','subject'],
 'symptom_candidates':['symptom','polarity','subject','persistence'],
 'product_mentions':['raw_text','usage_state','matched_catalog_hint']}
def score(text,row):
    gold=json.loads(row['messages'][2]['content']);result={'json_valid':False,'schema_valid':False,'stage3_valid':False,'exact_candidates':False,'error':None}
    try:pred=json.loads(text);result['json_valid']=True
    except Exception as e:result['error']=type(e).__name__;return result
    try:ext=NLUExtractionResult.model_validate(pred);result['schema_valid']=True
    except Exception as e:result['error']=type(e).__name__;return result
    pred=ext.model_dump(mode='json')
    try:
        req=NLURequest.model_validate_json(row['messages'][1]['content'])
        wl=load_nlu_whitelist(ROOT/'KB/Poppy_KB_v0.6.1/Poppy_KB_seed_v0.6.1.json')
        verify_nlu_extraction(ext,request=req,whitelist=wl);result['stage3_valid']=True
    except Exception as e:result['error']=type(e).__name__
    same=True
    for name,keys in KEYS.items():
        g=bag(gold[name],keys);p=bag(pred[name],keys);tp=sum((g&p).values())
        result[name]={'tp':tp,'fp':sum(p.values())-tp,'fn':sum(g.values())-tp}
        same &= g==p
    result['exact_candidates']=bool(same and set(gold['topics'])==set(pred['topics']) and pred['source_text']==gold['source_text'] and result['stage3_valid'])
    return result
def aggregate(records):
    n=len(records);out={'rows':n,'automated_reference_comparison_only':True,'human_approved':False}
    for key in ['json_valid','schema_valid','stage3_valid','exact_candidates']:
        out[key+'_rate']=sum(bool(r['nlu_metrics'][key]) for r in records)/n if n else None
    for field in KEYS:
        sums={key:sum(r['nlu_metrics'].get(field,{}).get(key,0) for r in records) for key in ['tp','fp','fn']}
        # 파싱/계약 실패 행은 gold 후보를 모두 누락한 것으로 반영해요.
        for r in records:
            if field not in r['nlu_metrics']:sums['fn']+=len(json.loads(r['reference_teacher_answer'])[field])
        tp,fp,fn=[sums[k] for k in ['tp','fp','fn']]
        sums['precision']=tp/(tp+fp) if tp+fp else None;sums['recall']=tp/(tp+fn) if tp+fn else None
        sums['f1']=2*tp/(2*tp+fp+fn) if 2*tp+fp+fn else None;out[field]=sums
    return out
