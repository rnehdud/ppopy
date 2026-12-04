from copy import deepcopy

import pytest
from fastapi.testclient import TestClient
from tools.control_plane_preview import create_app
from tools.preview_routine_approval import baseline
from beauty_agent.control_plane import ControlPlaneV3


@pytest.fixture
def completed():
    hub=ControlPlaneV3();client=TestClient(create_app(hub));request_id='approval-test'
    turn=client.post('/v3/turns',json={'request_id':request_id}).json()
    for _ in range(80):
        if turn['status']!='awaiting_user':break
        q=turn['questions'][0];ids={c['id'] for c in q['choices']}
        value={'method.friction':'strong','method.drying':'rubbing_strongly'}.get(q['id'].split('|')[-1],
                        'ordinary' if 'ordinary' in ids else 'unknown')
        turn=client.post('/v3/turns',json={'request_id':request_id,'choice_selection':{
            'question_id':q['id'],'turn_index':q['turn_index'],'choice_id':value}}).json()
    assert turn['status']=='completed'
    return hub,client,request_id


def patch(request_id, **kwargs):
    return {'request_id':request_id,'expected_revision':0,'explicit_user_approval':True,
            'approved_changes':[{'row_id':'r1','action':'update','schedule':'both','frequency':'3'}],**kwargs}


def test_completed_approval_is_atomic_in_memory_only_with_diff_and_cas(completed):
    hub,client,rid=completed;session=hub._sessions[rid];original=deepcopy(session.doc['rows'])
    proposal=client.get('/preview/routine/proposal',params={'request_id':rid}).json()
    assert proposal['expected_revision']==0
    response=client.post('/preview/routine/approve',json=patch(rid));assert response.status_code==200,response.text
    result=response.json()
    assert result['previous_revision']==0 and result['next_revision']==1
    assert result['saved'] is False and result['persisted_to_db'] is False
    assert result['requires_approval'] is True and result['production_enabled'] is False
    assert result['preview_applied'] is True
    assert result['routine_diff'][0]['before']['schedule']!=result['routine_diff'][0]['after']['schedule']
    assert baseline(session)[0]['frequency']=='3'
    assert session.doc['rows']==original  # Preserve the questionnaire audit; baseline is a separate preview projection.
    assert result['aws_handoff_payload']['explicit_user_approval'] is True
    assert client.post('/preview/routine/approve',json=patch(rid)).status_code==409


def test_hold_and_incomplete_sessions_cannot_approve(completed):
    hub,client,rid=completed
    start=client.post('/v3/turns',json={'request_id':'held-approval'}).json()
    assert client.post('/preview/routine/approve',json=patch('held-approval')).status_code==409
    final=client.post('/v3/turns',json={'request_id':'held-approval','choice_selection':{
        'question_id':'afa.stop','turn_index':start['questions'][0]['turn_index'],'choice_id':'stop'}}).json()
    assert final['status']=='held'
    assert client.post('/preview/routine/approve',json=patch('held-approval')).status_code==409
    assert 'preview_routine_baseline' not in hub._sessions['held-approval'].doc


@pytest.mark.parametrize('approval',[False,1,'true',None])
def test_explicit_boolean_approval_is_required(completed,approval):
    _,client,rid=completed
    assert client.post('/preview/routine/approve',json=patch(rid,explicit_user_approval=approval)).status_code==422


def test_invalid_second_change_does_not_partially_apply(completed):
    hub,client,rid=completed
    payload=patch(rid);payload['approved_changes'].append({'row_id':'absent','action':'remove'})
    assert client.post('/preview/routine/approve',json=payload).status_code==422
    assert 'preview_routine_baseline' not in hub._sessions[rid].doc


def test_proposal_diff_is_read_only_and_cross_origin_approval_is_rejected(completed):
    hub,client,rid=completed
    payload=patch(rid);payload.pop('explicit_user_approval')
    result=client.post('/preview/routine/proposal',json=payload).json()
    assert result['preview_applied'] is False and 'aws_handoff_payload' not in result
    assert 'preview_routine_baseline' not in hub._sessions[rid].doc
    assert client.post('/preview/routine/approve',json=patch(rid),headers={'Origin':'https://other.invalid'}).status_code==403


def test_previous_completed_status_cannot_approve_during_new_model_io(completed):
    import asyncio
    from tools.preview_routine_approval import completed_session, ApprovalConflict
    from beauty_agent.v3_contracts import RuntimeTurnRequestV3
    from beauty_agent.slm.rule_fallback import RuleBaselineFallback
    hub,_,rid=completed
    async def scenario():
        entered=asyncio.Event();release=asyncio.Event()
        class Delayed:
            async def generate(self,request):
                entered.set();await release.wait()
                return RuleBaselineFallback().build(request,reason='network_error')
        hub.slm_client=Delayed()
        task=asyncio.create_task(hub.handle_turn(RuntimeTurnRequestV3(request_id=rid)))
        await asyncio.wait_for(entered.wait(),2)
        try:
            with pytest.raises(ApprovalConflict):completed_session(hub,rid)
        finally:
            release.set();await task
    asyncio.run(scenario())
