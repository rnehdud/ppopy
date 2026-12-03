import json
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import pytest

from skin_engine.kb_preview import recommendation_slots as slots
from skin_engine.kb_preview import recommendation_explanations as explain
from skin_engine.kb_preview.app_bridge import digest
from skin_engine.kb_preview.recommendation_plan import render_core


@pytest.fixture
def plan():
    data = json.loads(Path('docs/launch_evidence/ledger/P3-A05-slm-first-20261130/regression-v1.json').read_text())
    return data[0]['plan']


def request(plan):
    return slots.envelopes(plan, context_sha256=digest(plan))[0][0]


def response(r, **changes):
    raw = {'items':[{'slot':s, 'text':'허용된 설명'} for s in r.slots]}
    raw.update(changes)
    return slots.receipt(r, json.dumps(raw))


def test_v2_ids_remain_server_side_and_bind_exactly(plan):
    r = request(plan)
    assert 'plan_id' not in r.packet and 'plan_revision' not in r.packet
    good, bad = slots.validate_response(response(r), r, plan=plan, context_sha256=digest(plan))
    assert len(good)==2 and not bad
    assert set(good)=={x['unit_id'] for x in r.slots.values()}
    assert explain.assemble(plan,good)['core']==render_core(plan)


@pytest.mark.parametrize('kind',['other_request','late','plan','context','request_hash'])
def test_stale_foreign_same_slot_rejected(plan,kind):
    r=request(plan); reply=response(r); current=deepcopy(plan);context=digest(plan)
    if kind=='other_request':reply=response(request(plan))
    elif kind=='late':r=replace(r,deadline=0);reply=response(r)
    elif kind=='plan':current['plan_revision']='different'
    elif kind=='context':context='different'
    else:reply=replace(reply,request_sha256='different')
    with pytest.raises(explain.ExplanationContractError):
        slots.validate_response(reply,r,plan=current,context_sha256=context)


@pytest.mark.parametrize('mode',['missing','duplicate','unknown','empty','extra','null'])
def test_unit_local_rejection(plan,mode):
    r=request(plan);items=[{'slot':s,'text':'설명'} for s in r.slots]
    uid=r.slots['U1']['unit_id']
    if mode=='missing':items.pop(0)
    elif mode=='duplicate':items.append(deepcopy(items[0]))
    elif mode=='unknown':items[0]['slot']='U99'
    elif mode=='empty':items[0]['text']=' '
    elif mode=='extra':items[0]['diagnosis']='invented'
    else:items[0]['text']=None
    good,bad=slots.validate_response(response(r,items=items),r,plan=plan,context_sha256=digest(plan))
    assert len(good)==1 and uid in bad
    if mode=='null':assert bad[uid]=='MODEL_ABSTAIN'
    assert explain.assemble(plan,good,rejected=bad)['core']==render_core(plan)


def test_content_mismatch_is_local_skip_and_all_core_retained(plan):
    plan=deepcopy(plan);plan['units'][0]['evidence'][0]['version']='withdrawn'
    requests,skipped=slots.envelopes(plan,context_sha256=digest(plan))
    assert skipped[plan['units'][0]['unit_id']]=='CONTENT_GAP'
    assert sum(len(r.slots) for r in requests)>2
    assert len(render_core(plan)['items'])>2


def test_timeout_and_empty_and_wrong_json_keep_core(plan):
    class Provider:
        contract=slots.CONTRACT
        identity={'model':'test'}
        def __call__(self,r):raise TimeoutError('synthetic')
    view,stats,_=explain.generate(plan,Provider(),development=True)
    assert stats['calls']>0 and stats['candidate_valid_units']==0
    assert view['core']==render_core(plan)
    r=request(plan)
    for raw in ('', '{"items":[],"items":[]}', '{"items":[],"hold":true}'):
        with pytest.raises(explain.ExplanationContractError):
            slots.validate_response(slots.receipt(r,raw),r,plan=plan,context_sha256=digest(plan))


def test_original_v1_plan_id_mistake_still_rejected(plan):
    req=explain.request_for(plan)
    with pytest.raises(explain.ExplanationContractError):
        explain.validate_response({'plan_id':'typo','plan_revision':req['plan_revision'],'explanations':[]},req)


def test_unsafe_candidate_is_recordable_but_not_approved(plan):
    r=request(plan)
    reply=response(r,items=[{'slot':'U1','text':'모든 제품을 중지하세요.'},{'slot':'U2','text':None}])
    good,bad=slots.validate_response(reply,r,plan=plan,context_sha256=digest(plan))
    assert '모든' in good[r.slots['U1']['unit_id']]['text']
    view=explain.assemble(plan,good,rejected=bad)
    assert all(x['status']=='TEMPLATE' for x in view['explanations'])
    assert view['core']==render_core(plan)  # structure != semantic correctness


def test_local_queue_respects_shared_deadline_without_loading_model():
    import threading
    import time
    from skin_engine.kb_preview.recommendation_local import LocalExplanationProvider
    p=LocalExplanationProvider.__new__(LocalExplanationProvider)
    p.lock=threading.Lock();p.timeout_seconds=0.01
    with pytest.raises(TimeoutError):
        with p._inference_slot(time.monotonic()-1):
            pytest.fail('Expired request entered inference')
    p.lock.acquire()
    try:
        with pytest.raises(TimeoutError):
            with p._inference_slot(time.monotonic()+0.01):
                pytest.fail('Busy expired request entered inference')
    finally:p.lock.release()
    with p._inference_slot(time.monotonic()+1):pass


def test_versioned_local_provider_rejects_legacy_request_without_loading_model(plan):
    from skin_engine.kb_preview.recommendation_local import LocalExplanationProvider
    p=LocalExplanationProvider.__new__(LocalExplanationProvider);p.contract=slots.CONTRACT
    with pytest.raises(explain.ProviderFailure):p(explain.request_for(plan))
    p.contract=None
    with pytest.raises(explain.ProviderFailure):p(request(plan))
