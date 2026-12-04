"""Synthetic HTTP smoke against one running preview; never writes operational records.

Run from the repo root after starting tools/control_plane_preview.py.
The report contains synthetic turns and mirror-safe fields, not calendar titles/tokens.
"""
import argparse
import json
import os
from pathlib import Path
import uuid
from urllib.request import Request, urlopen

ANSWERS = {
    'safety':'ordinary','preview.skin_state':'none','context.product_discomfort':'ordinary',
    'method.friction':'strong','method.drying':'rubbing_strongly','method.water_temperature':'warm',
    'method.tools':'hands','skin.dryness':'none','moisturizing.comfort':'comfortable',
    'moisturizing.after_wash_delay':'prompt_while_slightly_damp',
    'preview.pair_mode':'sequential','application.flow':'none','sun.coverage_gaps':'none',
}


def run_smoke(base_url):
    headers={'Content-Type':'application/json'}
    if os.environ.get('PPOPY_PROACTIVE_API_KEY'):
        headers['X-Ppopy-Proactive-Key']=os.environ['PPOPY_PROACTIVE_API_KEY']

    def api(path, body=None):
        req=Request(base_url.rstrip('/')+path,headers=headers,
                    data=None if body is None else json.dumps(body).encode())
        with urlopen(req,timeout=90) as response:return json.load(response)

    def drive(body, *, safety='ordinary'):
        turns=[body]
        for _ in range(100):
            if body['status']!='awaiting_user':return body,turns
            q=body['questions'][0];field=q['id'].split('|')[-1]
            options={c['id'] for c in q['choices']}
            candidate=safety if field=='safety' else ANSWERS.get(field,'unknown')
            if field=='preview.skin_state' and safety!='ordinary':candidate='irritated'
            if candidate not in options:
                candidate='unknown' if 'unknown' in options else next(c['id'] for c in q['choices'] if c['id']!='stop')
            assert body['trace']['slm_mode'] is None and body['trace']['rag_chunk_refs']==[]
            body=api('/v3/turns',{'request_id':body['request_id'],'choice_selection':{
                'turn_index':q['turn_index'],'question_id':q['id'],'choice_id':candidate}})
            turns.append(body)
        raise AssertionError('AFA did not terminate')

    report={'health':api('/health')}
    products=[]
    for category in ('cleanser','lotion','sunscreen'):
        p=api('/preview/catalog?category='+category)['products'][0]
        products.append({'product_id':p['product_id'],'version':p['version'],
                         'schedule':'evening' if category=='cleanser' else 'morning'})
    start=lambda:api('/preview/start',{'request_id':'smoke-'+uuid.uuid4().hex,'goal':'review','products':products})
    basic,turns=drive(start());report['consultation']={'final':basic,'turn_count':len(turns)}
    assert basic['status']=='completed' and basic['trace']['rag_chunk_refs']
    held,turns=drive(start(),safety='worsening');report['safety']={'final':held,'turn_count':len(turns)}
    assert held['status']=='held' and held['evidence_refs']==[], [(t['status'],[(q['id'],[c['id'] for c in q['choices']]) for q in t['questions']]) for t in turns]
    assert held['trace']['rag_chunk_refs']==[]
    sample=api('/preview/ios-bridge/sample')
    ios,turns=drive(api('/preview/ios-bridge/turn',sample))
    report['ios_bridge']={'input':sample,'final':ios,'turn_count':len(turns)}
    assert ios['status'] in ('completed','held')
    daily=api('/preview/daily/preset',{'preset_id':'daily_sun_cleansing','user_id':'default','force_refresh':True})
    report['daily']={'status':daily['recommendation']['status'],
        'weather':daily['weather'],'calendar_source':daily['calendar']['source'],
        'calendar_status':daily['calendar']['status'],'timeline':daily['timeline']}
    mirror=api('/proactive/mirror/latest?user_id=default');report['mirror']=mirror
    assert mirror['status']=='ready' and mirror['output_only'] is True
    assert 'slm_debug' not in mirror and 'calendar' not in mirror
    assert {v['slot'] for v in daily['timeline']} >= {'morning','evening'}
    proposal=api('/preview/routine/proposal?request_id='+basic['request_id'])
    patch={'request_id':basic['request_id'],'expected_revision':proposal['expected_revision'],
           'approved_changes':[{'row_id':proposal['routine'][0]['row_id'],
                                'action':'update','schedule':'both','frequency':'3'}]}
    diff=api('/preview/routine/proposal',patch)
    assert diff['preview_applied'] is False
    applied=api('/preview/routine/approve',{**patch,'explicit_user_approval':True})
    assert applied['saved'] is False and applied['persisted_to_db'] is False
    assert applied['next_revision']==proposal['expected_revision']+1
    report['local_approval']=applied
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base-url',default='http://127.0.0.1:4188')
    parser.add_argument('--report',type=Path,default=Path('outputs/e2e-web-ios-bridge/smoke.json'))
    args=parser.parse_args()
    report=run_smoke(args.base_url)
    args.report.parent.mkdir(parents=True,exist_ok=True)
    args.report.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({'passed':True,'consultation':report['consultation']['final']['status'],
        'ios':report['ios_bridge']['final']['status'],'safety':report['safety']['final']['status'],
        'mirror':report['mirror']['status'],'backend':report['health']['inference_backend']}))
