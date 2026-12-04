from copy import deepcopy
import json

from beauty_agent.slm.prompt_builder import (
    build_messages, SYSTEM_PROMPT_CONTEXT_V3, enrich_user_context_with_days_ago,
    valid_previous_report_days_ago,
)
from beauty_agent.v3_contracts import SLMRequest
import pytest


def request(two=False):
    keys=['r1~morning|context.product_discomfort']
    if two: keys.append('r2~morning|context.product_discomfort')
    return SLMRequest(mode='solution',confirmed_observations={
        key:{'variable_id':'context.product_discomfort','state':'known',
             'value':'ordinary' if index==0 else 'exception','source':'user_report',
             'confirmed_by_user':True} for index,key in enumerate(keys)},
        product_evidence=[{'row_id':'r1','product_id':'synthetic-A','version':'unknown','status':'unknown'}],
        user_context={'schema':'ios-field-context-v1','context_as_of':'2026-12-03T09:00:00+09:00',
            'selected_routine':[{'row_id':'r1','product_id':'synthetic-A','schedule':'morning','site':'face'}],
            '_report_labels':{keys[0]:{'ordinary':'아니오'}},
            'current_reports':[{'fact_id':key,'field':'context.product_discomfort',
                'state':'known','value':'ordinary' if index==0 else 'exception',
                'observed_at':'2026-12-02T08:00:00+09:00','reference':'synthetic:receipt',
                'validity':{'state':'current'}} for index,key in enumerate(keys)],
            'previous_reports':[{'field':'method.friction','recorded_at':'2026-12-01T08:00:00+09:00',
                                 'value':'strong','state':'known'}]})


def test_single_scope_has_training_aliases_without_mutating_provenance():
    raw=request(); before=deepcopy(raw.model_dump())
    messages=build_messages(raw); payload=json.loads(messages[1]['content'])
    context=payload['user_context']; report=context['current_reports'][0]
    assert SYSTEM_PROMPT_CONTEXT_V3.replace('각 절 1~2문장','각 절 2~3문장') in messages[0]['content']
    assert context['schema_version']=='authenticated-user-context-v3'
    assert report['report']=='아니오' and report['source_id']=='C1'
    assert report['routine_use_id']=='r1~morning' and report['period']=='morning'
    assert report['observation_ref']=='/confirmed_observations/context.product_discomfort'
    assert report['observed_at']=='2026-12-02T08:00:00+09:00'
    assert report['reference']=='synthetic:receipt' and report['validity']=={'state':'current'}
    assert report['occurred_at'] is None
    row=context['selected_routine'][0]
    assert row['period']=='morning' and row['body_site']=='face' and row['position']==1
    assert context['previous_reports'][0]['days_ago']==2
    assert payload['allowed_evidence_refs']==[]  # Identity is not reviewed evidence.
    assert '_report_labels' not in context
    assert raw.model_dump()==before


def test_conflicting_product_scopes_never_flatten_to_the_last_value():
    payload=json.loads(build_messages(request(two=True))[1]['content'])
    observations=payload['confirmed_observations']
    assert 'context.product_discomfort' not in observations
    assert not any('|' in key for key in observations)
    for report in payload['user_context']['current_reports']:
        expected='ordinary' if report['routine_use_id']=='r1~morning' else 'exception'
        assert report['value']==expected and report['state']=='known'
        assert 'observation_ref' not in report and 'scope' not in report
    assert 'product_id' not in payload['user_context']['selected_routine'][0]


def test_stale_days_ago_is_recomputed_and_future_reports_have_no_age():
    context={'context_as_of':'2026-12-03T09:00:00+09:00','previous_reports':[
        {'recorded_at':'2026-12-02T09:00:00+09:00','days_ago':99},
        {'recorded_at':'2026-12-04T09:00:00+09:00','days_ago':2}]}
    result,_=enrich_user_context_with_days_ago(context)
    assert result['previous_reports'][0]['days_ago']==1
    assert 'days_ago' not in result['previous_reports'][1]
    assert valid_previous_report_days_ago(context)=={1}
    assert context['previous_reports'][0]['days_ago']==99


@pytest.mark.parametrize('count', [3, 6])
def test_routine_metadata_is_whitelisted_and_cannot_inflate_daily(count):
    raw=request()
    rows=[]
    for i in range(count):
        rows.append({'row_id':str(i),'product_ref':f'catalog:p{i}@1',
                     'period':'morning','body_site':'face','position':i+1,
                     'routine_use_id':f'{i}~morning',
                     **{key:'internal noise '*2000 for key in (
                         'confirmation','draft_policy_version','draft_reason','answers',
                         'event_answers','stage','stage_label','temporary_name',
                         'usage_hint','label_instructions')}})
    raw.user_context['selected_routine']=rows
    # Five realistic-sized evidence chunks remain intact, not truncated for budget.
    from beauty_agent.slm.context_projection import project_context_payload
    payload=raw.model_dump(mode='json')
    payload['rag_chunks']=[{'ref_id':f'ref:test-{i}','text':'evidence '*100} for i in range(5)]
    wire=project_context_payload(payload)
    keys={'row_id','product_ref','period','body_site','position','routine_use_id'}
    assert all(set(r)==keys for r in wire['user_context']['selected_routine'])
    assert wire['rag_chunks']==payload['rag_chunks']
    assert len(json.dumps(wire)) < 15000
    system=build_messages(raw,daily_mode=True)[0]['content']
    assert 'solution 제목은' not in system
    assert '각 절 1~2문장' not in system
    assert '입력에 없는 브랜드명이나 성분' in system
    assert 'solution 제목은' in build_messages(raw)[0]['content']


def test_session_omits_unset_context_but_keeps_explicit_unknown_and_declined():
    from types import SimpleNamespace
    from beauty_agent.control_plane import ControlPlaneV3
    session=SimpleNamespace(user_context=None,doc={
        'context':{'discomfort':None,'concern':'unknown','goal':'skipped'},'rows':[]},
        last_controls=[],context_as_of='2026-12-03T09:00:00+09:00',
        bridge=SimpleNamespace(engine=SimpleNamespace(catalog={})))
    reports=ControlPlaneV3()._session_user_context(session)['current_reports']
    fields={r['field'] for r in reports}
    assert 'context.discomfort' not in fields
    assert {'context.concern','context.goal'} <= fields


def test_solution_expands_but_hold_and_daily_keep_their_own_contracts():
    raw=request()
    solution=build_messages(raw)[0]['content']
    assert '각 절 2~3문장' in solution and '각 절 1~2문장' not in solution
    assert '핵심 근거 내용을 구체적으로 요약' in solution
    assert '입력에 없는 브랜드명이나 성분' in solution
    hold=build_messages(raw.model_copy(update={'mode':'hold'}))[0]['content']
    assert '각 절 1~2문장' in hold and '각 절 2~3문장' not in hold
    assert '핵심 근거 내용을 구체적으로 요약' not in hold
    assert '루틴·제품·세안 또는 도포 지시·대체 후보 추천 없이' in hold
    daily=build_messages(raw,daily_mode=True)[0]['content']
    assert '각 절 2~3문장' not in daily and 'solution 제목은' not in daily
