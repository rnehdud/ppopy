import asyncio
from copy import deepcopy
import json

import pytest
from fastapi.testclient import TestClient
from beauty_agent.control_plane import ControlPlaneV3
from tools.control_plane_preview import create_app
from tools.control_plane_catalog import Catalog, DEFAULT_CATALOG_ROOT
from tools.ios_lambda_runtime import execute, export_session, restore_session


def sample():
    catalog = Catalog(DEFAULT_CATALOG_ROOT)
    client = TestClient(create_app(ControlPlaneV3(), catalog=catalog))
    payload = client.get('/preview/ios-bridge/sample').json()
    return {'action': 'turn', 'request_id': payload['request_id'],
            'payload': payload, 'catalog': catalog.products}


def test_completed_state_survives_json_cold_start_and_daily_is_read_only():
    async def scenario():
        packet = sample()
        result = await execute(packet, hub=ControlPlaneV3())
        assert result['response']['status'] == 'completed'
        assert 'trace' not in result['response']
        assert result['proposal']['expected_revision'] == 1
        state = json.loads(json.dumps(result['state']))
        hub = ControlPlaneV3()
        restore_session(hub, state, packet['request_id'])
        assert export_session(hub, packet['request_id']) == state
        daily = await execute({'action': 'daily', 'request_id': packet['request_id'], 'state': state}, hub=ControlPlaneV3())
        assert daily['daily']['calendar']['status'] == 'unknown'
        assert daily['daily']['weather']['status'] == 'unknown'
        assert 'slm_debug' not in daily['daily']
        assert state == result['state']
    asyncio.run(scenario())


def test_followup_uses_same_request_and_rejects_wrong_session():
    async def scenario():
        packet = sample()
        packet['payload']['field_context']['facts'] = {}
        result = await execute(packet, hub=ControlPlaneV3())
        assert result['response']['status'] == 'awaiting_user'
        q = result['response']['questions'][0]
        next_packet = {'action': 'turn', 'request_id': packet['request_id'], 'state': result['state'],
                       'selection': {'question_id': q['id'], 'turn_index': q['turn_index'], 'choice_id': q['choices'][0]['id']}}
        resumed = await execute(next_packet, hub=ControlPlaneV3())
        assert resumed['response']['request_id'] == packet['request_id']
        assert resumed['state']['values']['turn_index'] > result['state']['values']['turn_index']
        wrong = deepcopy(next_packet)
        wrong['request_id'] = 'another-member'
        with pytest.raises(ValueError): await execute(wrong, hub=ControlPlaneV3())
        with pytest.raises(ValueError):
            await execute({'action': 'daily', 'request_id': packet['request_id'], 'state': result['state']}, hub=ControlPlaneV3())
    asyncio.run(scenario())


def test_daily_preserves_unknown_order_after_saved_session_restore():
    async def scenario():
        packet = sample()
        result = await execute(packet, hub=ControlPlaneV3())
        state = json.loads(json.dumps(result['state']))
        row = state['values']['doc']['rows'][0]
        order = row['order']
        row['order'] = None
        row['confirmation']['order']['value'] = None
        row['period_orders'] = {'evening': order}
        row['confirmation']['period_orders'] = {'value':{'evening':order},'source':'user_summary_confirmation'}
        before = deepcopy(state)
        daily = await execute({'action':'daily', 'request_id':packet['request_id'], 'state':state}, hub=ControlPlaneV3())
        assert daily['daily']['routine'][0]['order'] is None
        assert daily['daily']['routine'][0]['period_orders'] == {'evening':order}
        assert daily['daily']['recommendation']['status'] in {'completed','held'}
        assert state == before
    asyncio.run(scenario())


def test_async_budget_is_validated_and_does_not_change_safety_input(monkeypatch):
    async def scenario():
        packet = sample()
        hub = ControlPlaneV3()
        calls = []
        original = hub.slm_client.generate
        async def observed(request):
            calls.append(request)
            return await original(request)
        hub.slm_client.generate = observed
        monkeypatch.setenv('PPOPY_AGENT_SLM_TIMEOUT_SECONDS','60')
        result=await execute(packet,hub=hub)
        assert result['response']['status']=='completed'
        assert calls and all(r.timeout_seconds==60 for r in calls)
        monkeypatch.setenv('PPOPY_AGENT_SLM_TIMEOUT_SECONDS','61')
        with pytest.raises(ValueError):await execute(packet,hub=ControlPlaneV3())
    asyncio.run(scenario())


def test_explicit_scoped_daily_followup_restores_guard_without_changing_original_state():
    async def scenario():
        packet=sample();result=await execute(packet,hub=ControlPlaneV3())
        original=deepcopy(result['state']);state=deepcopy(original)
        values=state['values'];history=values['doc']['afa_review']['history']
        key=next(k for k,v in history if k.endswith('|context.product_discomfort'))
        history[:]=[[k,v] for k,v in history if k!=key]
        values['ios_projection']['confirmed_observations'].pop(key,None)
        held=await execute({'action':'daily','request_id':packet['request_id'],'state':state},hub=ControlPlaneV3())
        assert held['daily']['recommendation']['status']=='held'
        history.append([key,'ordinary'])
        values['ios_projection']['confirmed_observations'][key]={'variable_id':'context.product_discomfort','state':'known','value':'ordinary','source':'user_report','confirmed_by_user':True}
        values['user_context']['current_reports'].append({'fact_id':key,'field':'context.product_discomfort','scope':key.split('|')[0],'state':'known','value':'ordinary','source':'user_report','reused':False,'recorded_at':None})
        ready=await execute({'action':'daily','request_id':packet['request_id'],'state':state},hub=ControlPlaneV3())
        assert ready['daily']['recommendation']['status']=='completed'
        assert result['state']==original
        history.append([key,'exception'])
        values['ios_projection']['confirmed_observations'][key]['value']='exception'
        held=await execute({'action':'daily','request_id':packet['request_id'],'state':state},hub=ControlPlaneV3())
        assert held['daily']['recommendation']['status']=='held'
    asyncio.run(scenario())
