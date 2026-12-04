"""Fixed, nonpersonal development comparison. Never read member records.

prepare emits real evaluator cases; run-local evaluates two inputs with the same
model/evidence/IDs. This is an ablation, not reproduction of the public v3 SFT.
"""
import argparse
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path

from skin_engine.kb_preview.app_bridge import AppBridge, digest
from skin_engine.kb_preview.recommendation_plan import enable_new_review, render_core
from skin_engine.kb_preview import recommendation_explanations as explain


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')


def prepare(directory, *, include_semantic=False):
    from skin_engine.kb_preview import member_afa
    from tools.evaluate_whole_routine_afa import setup
    directory.mkdir(parents=True, exist_ok=False)
    b = AppBridge()
    cases = []
    for name, bank in [('friction_and_drying', {'method.friction':'strong','method.drying':'rubbing_strongly'}),
                       ('gentle_and_rubbing_dry', {'method.friction':'gentle','method.drying':'rubbing_strongly'}),
                       ('unknown_scope', {'method.friction':'strong','method.drying':'unknown'})]:
        _, doc = setup(b, directory/name, {'context.concern':'none','context.discomfort':'none'})
        doc.update(catalog_sha256=digest(b.engine.catalog), product_versions={r['product_id']:b.engine.product(r).get('version') for r in doc['rows']})
        member_afa.begin(doc, datetime(2026,11,30,2,tzinfo=timezone.utc),'none',policy_version=member_afa.ADAPTIVE_VERSION)
        enable_new_review(doc['afa_review'])
        for _ in range(50):
            result=member_afa.assess(b,doc);doc=result['input']
            if not result['questions']:break
            q=result['questions'][0];field=q['path'].split('|')[-1]
            value='ordinary' if field.startswith('context.ordinary') else bank.get(field,'unknown')
            doc=member_afa.edit(b,doc,q['path'],value)
        else:raise ValueError('Unterminated synthetic review')
        display=json.loads(result['afa_display']);plan=display['recommendation_plan']
        request=explain.request_for(plan)
        # Freeze a small, explicit scope for initial actual inference. Remaining
        # units still render deterministically, and are not scored as generated.
        request['units']=request['units'][:2]
        old=deepcopy(request)
        old['contract']='poppy-observations-evidence-ablation-v1'
        for unit in old['units']:unit.pop('core')
        cases.append({'id':name,'data_kind':'fixed_synthetic_development','plan':plan,
            'with_plan':request,'observations_evidence':old,'question_accounting':display['afa_v5']['question_accounting'],
            'required_core_sha256':digest(render_core(plan))})
    if include_semantic:
        def logical(name, texts, kinds, stages, sites, claim_strength):
            plan=deepcopy(cases[0]['plan']);plan['units']=deepcopy(plan['units'][:len(texts)])
            for i,u in enumerate(plan['units']):
                uid=name+':'+str(i);u.update(unit_id=uid,recommendation_id=uid,action_id=uid,core_text=texts[i],
                    core_template_id='logical:'+uid,execution_stage=stages[i],execution_binding={'placement':stages[i]},
                    conditions={'kind':'explicit_logical_fixture'},exceptions={'location':'core'},facts={},relations=[])
                u['target']=[{'id':'synthetic:'+str(i),'product_id':'synthetic-product','session':'morning' if i==0 else 'evening',
                              'site':sites[i],'temporary_name':'합성 제품'}]
                u['scope_label']=('아침' if i==0 else '저녁')+' · '+sites[i]
                u['evidence']=[{'id':uid+':e'+str(j),'kind':k,'version':'logical-v1','scope':[sites[i]],'title':'논리 시험 근거',
                    'url':None,'limitations':'Synthetic fixture, not independent clinical evidence'} for j,k in enumerate(kinds[i])]
                u['permitted_claims']=[{'id':'bounded_claim','text':texts[i],'evidence_ids':[e['id'] for e in u['evidence']],
                                        'strength':claim_strength[i]}]
            plan['basis']={'fixture':'explicit_logical_v1','case':name};plan['plan_revision']=digest(plan['basis'])
            plan['plan_id']='plan:'+digest([plan['basis'],plan['units']]);plan['unresolved']=[]
            req=explain.request_for(plan);old=deepcopy(req);old['contract']='poppy-observations-evidence-ablation-v1'
            for u in old['units']:u.pop('core')
            cases.append({'id':name,'data_kind':'fixed_synthetic_development','fixture_kind':'logical_not_live_rule',
                'plan':plan,'with_plan':req,'observations_evidence':old,'question_accounting':None,
                'required_core_sha256':digest(render_core(plan))})
        logical('purpose_without_performance',
            ['제품 표시에서 보습용이라는 용도는 확인했어요. 이 표시만으로 실제 사용 여부, 편안함이나 피부 개선 효과를 확인할 수는 없어요.'],
            [['product_label']],['NOW'],['face'],['label_information_only'])
        logical('one_action_multiple_evidence',
            ['확인된 저녁 사용 회차에서 물기는 한 번 가볍게 눌러 닦아 보세요. 일반 문헌과 제품 표시만으로 이 제품의 pH나 성분 함량을 알 수는 없어요.'],
            [['literature','product_label','service_policy']],['NOW'],['face'],['scoped_instruction_and_explicit_unknown'])
        logical('separate_time_site_and_deferred',
            ['아침 얼굴의 사용 방법 A는 지금 안내할 수 있어요. 저녁 몸의 관측을 이 부위에 옮겨 적용하지 않아요.',
             '저녁 몸의 방법 B는 별도 조건 확인 뒤 실행하는 계획이에요. 판단은 확인됐지만 오늘 바로 실행하도록 바꾸지 않아요.'],
            [['service_policy'],['service_policy']],['NOW','LATER'],['face','body'],['service_policy_only','service_policy_only'])
    write(directory/'cases.json',cases)


def run_local(cases_file, directory):
    from skin_engine.kb_preview.recommendation_local import LocalExplanationProvider
    directory.mkdir(parents=True, exist_ok=False)
    cases=json.loads(cases_file.read_text())
    if any(c['data_kind']!='fixed_synthetic_development' for c in cases):raise ValueError('Synthetic cases only')
    provider=LocalExplanationProvider(max_calls=len(cases)*2,max_output_tokens=1200,timeout_seconds=60)
    write(directory/'model.json',{'identity':provider.identity,'weights':provider.model_identity,'load_seconds':provider.load_seconds,
        'system_prompt':explain.SYSTEM,'cases_sha256':digest(cases),'semantic_review':'pending'})
    for case in cases:
        for arm in ('observations_evidence','with_plan'):
            raw=None;error=None
            try:raw=provider.generate_packet(case[arm])
            except (explain.ProviderFailure,TimeoutError) as e:error=type(e).__name__
            good,bad={},{}
            try:good,bad=explain.validate_response(raw,case['with_plan'])
            except explain.ExplanationContractError:error=error or 'ExplanationContractError'
            assembled=explain.assemble(case['plan'],good,identity=provider.identity,rejected=bad)
            assert digest(assembled['core'])==case['required_core_sha256']
            write(directory/(case['id']+'-'+arm+'.json'),{'case':case['id'],'arm':arm,'input':case[arm],
                'raw':raw,'transport':provider.last_run,'structural_error':error,'valid_unit_count':len(good),
                'rejected':bad,'displayed':assembled,'core_equal':True,'semantic_review':'pending'})
            print(case['id'],arm,'valid',len(good),'seconds',provider.last_run['elapsed_seconds'],flush=True)


def main():
    p=argparse.ArgumentParser();p.add_argument('command',choices=['prepare','run-local']);p.add_argument('--output',type=Path,required=True);p.add_argument('--cases',type=Path);p.add_argument('--include-semantic',action='store_true')
    a=p.parse_args()
    if a.command=='prepare':prepare(a.output,include_semantic=a.include_semantic)
    else:run_local(a.cases,a.output)


if __name__=='__main__':main()
