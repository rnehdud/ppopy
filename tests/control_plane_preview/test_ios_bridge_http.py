from fastapi.testclient import TestClient
from tools.control_plane_preview import create_app
from beauty_agent.control_plane import ControlPlaneV3
from copy import deepcopy

import pytest


def ios_client():
    from tools.control_plane_catalog import Catalog, DEFAULT_CATALOG_ROOT
    from beauty_agent.slm.rule_fallback import RuleBaselineFallback

    class RecordingModel:
        def __init__(self):
            self.requests = []

        async def generate(self, request):
            self.requests.append(request)
            return RuleBaselineFallback().build(request, reason='network_error')

    model = RecordingModel()
    hub = ControlPlaneV3(slm_client=model)
    client = TestClient(create_app(hub, catalog=Catalog(DEFAULT_CATALOG_ROOT)))
    return hub, client, model, client.get('/preview/ios-bridge/sample').json()


def answer(client, body, choice_id):
    question = body['questions'][0]
    response = client.post('/v3/turns', json={
        'request_id': body['request_id'], 'choice_selection': {
            'question_id': question['id'], 'turn_index': question['turn_index'],
            'choice_id': choice_id}})
    assert response.status_code == 200, response.text
    return response.json()


def test_ios_bridge_is_additive_and_does_not_accept_plan_as_model_input():
    hub=ControlPlaneV3()
    client=TestClient(create_app(hub))
    data={'request_id':'ios-http','context_as_of':'2026-12-03T09:00:00+09:00',
          'field_context':{'schema':'synthetic-v1','portfolio_revision':1,'facts':{},
             'routine':[{'row_id':'r1','product_id':'unverified-ios-product','schedule':'morning','site':'face'}],
             'judgment':{'status':'COMPLETE'},'recommendation':{'secret':'NEVER_FORWARD'}}}
    response=client.post('/preview/ios-bridge/turn',json=data)
    assert response.status_code==200,response.text
    body=response.json()
    assert body['status'] in {'held','awaiting_user'}
    assert body['saved'] is False and body['production_enabled'] is False
    assert 'NEVER_FORWARD' not in str(hub._sessions['ios-http'].ios_projection)
    assert client.post('/preview/ios-bridge/turn',json=data).status_code==422


def test_full_ios_sample_uses_rag_history_and_post_model_guardrail():
    from tools.control_plane_catalog import Catalog, DEFAULT_CATALOG_ROOT
    from beauty_agent.v3_contracts import SLMResponse
    class WrongDateModel:
        def __init__(self):self.requests=[]
        async def generate(self,request):
            self.requests.append(request)
            return SLMResponse(mode=request.mode,content=(
                '### 핵심 안내\n8일 전 보고를 바탕으로 설명해요.\n\n'
                '### 근거 및 이유\n확인된 근거만 참고해요.\n\n'
                '### 확인이 필요한 한계\n미확인 값은 단정하지 않아요.'))
    model=WrongDateModel();hub=ControlPlaneV3(slm_client=model)
    client=TestClient(create_app(hub,catalog=Catalog(DEFAULT_CATALOG_ROOT)))
    payload=client.get('/preview/ios-bridge/sample').json()
    response=client.post('/preview/ios-bridge/turn',json=payload)
    assert response.status_code==200,response.text
    body=response.json()
    assert body['status']=='completed',body
    assert len(model.requests)==1 and model.requests[0].rag_chunks
    assert model.requests[0].user_context['previous_reports'][0]['days_ago']==3
    assert 'relative_date_mismatch' in body['trace']['guardrail_flags']
    assert body['trace']['slm_fallback_used'] is True
    assert 'synthetic_ignored' not in str(model.requests[0].model_dump())


def test_ios_auto_answers_preserve_original_observation_provenance():
    from beauty_agent.ios_bridge import adapt_ios_context
    hub, client, model, payload = ios_client()
    key = 'r1~evening|method.friction'
    payload['context_as_of'] = '2026-12-03T18:00:00+09:00'
    payload['field_context']['facts'][key].update(
        observed_at='2026-12-02T21:15:00+09:00', reference='synthetic:report-17',
        validity={'state': 'current', 'reason': 'explicit_user_report'}, scope='r1~evening')
    before = deepcopy(payload)
    expected = adapt_ios_context(payload)['user_context']['current_reports']
    response = client.post('/preview/ios-bridge/turn', json=payload)
    assert response.status_code == 200, response.text
    assert response.json()['status'] == 'completed'
    assert model.requests[-1].user_context['current_reports'] == expected
    assert payload == before


def test_ios_followup_observations_merge_and_latest_confirmation_wins():
    hub, client, model, payload = ios_client()
    response = client.post('/preview/ios-bridge/turn', json=payload)
    assert response.status_code == 200 and response.json()['status'] == 'completed'
    response = client.post('/v3/turns', json={
        'request_id': payload['request_id'], 'observations': {
            'preview.skin_state': {'variable_id': 'preview.skin_state', 'state': 'known',
                'value': 'dry', 'source': 'user_report', 'confirmed_by_user': True},
            'skin.dryness': {'variable_id': 'skin.dryness', 'state': 'known',
                'value': 'persistent', 'source': 'user_report', 'confirmed_by_user': True}}})
    assert response.status_code == 200, response.text
    assert response.json()['status'] == 'completed'
    request = model.requests[-1]
    assert request.confirmed_observations['skin.dryness'].value == 'persistent'
    assert request.confirmed_observations['preview.skin_state'].value == 'dry'
    assert request.confirmed_observations['r1~evening|method.friction'].value == 'strong'
    current = {r['fact_id']: r for r in request.user_context['current_reports']}
    assert current['preview.skin_state']['value'] == 'dry'
    assert current['skin.dryness']['value'] == 'persistent'


@pytest.mark.parametrize('frequency', [None, 'omitted'])
def test_ios_unknown_frequency_can_open_routine_proposal(frequency):
    hub, client, model, payload = ios_client()
    row = payload['field_context']['routine'][0]
    if frequency == 'omitted':
        row.pop('frequency')
    else:
        row['frequency'] = frequency
    payload['field_context']['facts']['r1~evening|actual_use'] = {
        'field': 'actual_use', 'state': 'known', 'source': 'user_report', 'value': 'yes'}
    response = client.post('/preview/ios-bridge/turn', json=payload)
    assert response.status_code == 200 and response.json()['status'] == 'completed'
    proposal = client.get('/preview/routine/proposal', params={'request_id': payload['request_id']})
    assert proposal.status_code == 200, proposal.text
    assert proposal.json()['routine'][0]['frequency'] == 'unknown'


@pytest.mark.parametrize('bad_nested', ['null_uses', 'list_draft_id', 'non_object_use', 'null_rows'])
def test_ios_invalid_nested_types_return_422_without_session(bad_nested):
    hub, client, model, payload = ios_client()
    if bad_nested == 'null_uses':
        payload['field_context']['uses'] = None
    elif bad_nested == 'non_object_use':
        payload['field_context']['uses'] = ['invalid']
    elif bad_nested == 'null_rows':
        payload['draft'] = {'rows': None}
    else:
        payload['draft'] = {'rows': [{'id': [], 'product_id': 'synthetic'}]}
    response = client.post('/preview/ios-bridge/turn', json=payload)
    assert response.status_code == 422, response.text
    assert response.json()['error']['code'] == 'invalid_ios_context'
    assert payload['request_id'] not in hub._sessions
    assert not model.requests


def test_one_request_ios_completion_uses_same_review_formatter():
    hub, client, model, payload = ios_client()
    response = client.post('/preview/ios-bridge/turn', json=payload)
    assert response.status_code == 200 and response.json()['status'] == 'completed'
    body = response.json()
    assert '### 이번 점검의 범위' in body['message']
    # A terminal iOS response and a terminal /v3/turns response share presentation.
    resumed = client.post('/v3/turns', json={'request_id': payload['request_id']})
    assert resumed.status_code == 200
    assert body['message'] == resumed.json()['message']
    assert body['evidence_refs'] == resumed.json()['evidence_refs']


def test_ios_pending_facts_are_reused_after_manual_answer():
    hub, client, model, payload = ios_client()
    payload['field_context']['facts'].pop('r1~evening|context.product_discomfort')
    response = client.post('/preview/ios-bridge/turn', json=payload)
    assert response.status_code == 200
    body = response.json()
    assert body['status'] == 'awaiting_user'
    assert body['questions'][0]['id'] == 'r1~evening|context.product_discomfort'
    assert not model.requests
    result = answer(client, body, 'ordinary')
    assert result['status'] == 'completed', result
    assert len(model.requests) == 1
    assert model.requests[0].confirmed_observations['r1~evening|method.friction'].value == 'strong'


def test_manual_answer_does_not_copy_old_provenance_or_rewrite_other_facts():
    hub, client, model, payload = ios_client()
    key = 'r1~evening|method.friction'
    payload['field_context']['facts'][key].update(
        source='automated_extraction', reference='synthetic:unconfirmed-extraction')
    untouched = deepcopy(payload['field_context']['facts']['r1~evening|context.product_discomfort'])
    response = client.post('/preview/ios-bridge/turn', json=payload)
    body = response.json()
    assert response.status_code == 200 and body['status'] == 'awaiting_user'
    assert body['questions'][0]['id'] == key
    result = answer(client, body, 'gentle')
    assert result['status'] == 'completed'
    request = model.requests[-1]
    assert request.confirmed_observations[key].value == 'gentle'
    reports = {r['fact_id']: r for r in request.user_context['current_reports']}
    assert reports[key]['source'] == 'user_report'
    assert reports[key]['recorded_at'] is None
    assert 'reference' not in reports[key] and 'observed_at' not in reports[key]
    for name, value in untouched.items():
        assert reports['r1~evening|context.product_discomfort'][name] == value


def test_historical_ios_fact_does_not_auto_answer_current_question():
    hub, client, model, payload = ios_client()
    key = 'r1~evening|method.friction'
    payload['field_context']['facts'][key]['reused'] = True
    response = client.post('/preview/ios-bridge/turn', json=payload)
    body = response.json()
    assert response.status_code == 200 and body['status'] == 'awaiting_user'
    assert body['questions'][0]['id'] == key
    assert not model.requests
    result = answer(client, body, 'gentle')
    assert result['status'] == 'completed'
    request = model.requests[-1]
    assert request.confirmed_observations[key].value == 'gentle'
    assert any(r['fact_id'] == key and r['value'] == 'strong'
               for r in request.user_context['previous_reports'])


def test_normal_consultation_gets_factual_context_without_invented_history():
    from tools.smoke_e2e_preview import ANSWERS
    from beauty_agent.slm.prompt_builder import build_messages
    import json
    hub, client, model, sample = ios_client()
    row=sample['field_context']['routine'][0]
    response=client.post('/preview/start',json={'request_id':'normal-context','goal':'review',
        'products':[{'product_id':row['product_id'],'version':row['product_version'],'schedule':'evening'}]})
    assert response.status_code==200
    body=response.json()
    for _ in range(50):
        if body['status']!='awaiting_user':break
        q=body['questions'][0]
        body=answer(client,body,ANSWERS.get(q['id'].rsplit('|',1)[-1],'unknown'))
    assert body['status']=='completed'
    request=model.requests[-1]
    assert request.user_context['previous_reports']==[]
    assert request.user_context['selected_routine'][0]['row_id']=='r1'
    assert all(r['recorded_at'] is None for r in request.user_context['current_reports'])
    payload=json.loads(build_messages(request)[1]['content'])
    assert payload['user_context']['schema_version']=='authenticated-user-context-v3'
    assert payload['user_context']['selection_only'] is True
    assert payload['user_context']['current_reports']


def test_ios_uses_only_server_validated_versioned_nonclinical_catalog_evidence():
    hub, client, model, sample = ios_client()
    response=client.post('/preview/ios-bridge/turn',json=sample)
    assert response.status_code==200 and response.json()['status']=='completed'
    request=model.requests[-1]
    product=request.product_evidence[0]
    assert product['verification_scope']=='nonclinical_catalog_fields'
    assert product['version']==sample['field_context']['routine'][0]['product_version']
    assert product['evidence_ref'] in request.allowed_evidence_refs
    assert product['row_id']=='r1' and product['schedule']=='evening'
    assert set(product['confirmed_facts']) <= {
        'product.fragrance','product.alcohol','product.surfactant_class',
        'product.rinse_required','product.format'}
