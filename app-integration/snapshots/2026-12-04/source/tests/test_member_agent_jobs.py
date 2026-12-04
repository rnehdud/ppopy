from test_member_agent_http import enabled, stub, local_endpoint, postgres17, public_member, public_vault, scoped_case, review, worker
from test_kb_member_completion import body
import pytest

pytestmark = pytest.mark.usefixtures('postgres17')


def setup(local_endpoint, monkeypatch):
    from skin_engine.kb_preview import member_agent, member_http, member_slm_request, member_agent_jobs as jobs
    h, bridge, request, op = enabled(local_endpoint, monkeypatch)
    original = member_agent.load
    config = {**original('member_agent'), 'async': {**original('member_agent')['async'], 'enabled': True}}
    for mod in (member_agent, member_http):
        monkeypatch.setattr(mod, 'load', lambda name: config if name == 'member_agent' else original(name))
    monkeypatch.setattr(member_slm_request, 'from_saved_result', lambda r: {'mode': 'solution'})
    calls=[]; wakes=[]
    def invoke(packet):
        calls.append(packet)
        return stub(packet)
    monkeypatch.setattr(member_agent, 'invoke', invoke)
    monkeypatch.setattr(jobs, 'wake', lambda factory, context, token, operation, step, ref: wakes.append((step,ref)))
    def execute(index=0):
        step, ref = wakes[index]
        marker=jobs.execution.set(ref)
        try:return request('intake', dict(command='agent_execute',operation_ref=op,expected_step=step))
        finally:jobs.execution.reset(marker)
    return h, request, op, calls, wakes, execute, config


def test_pending_survives_reopen_claim_is_once_and_result_recovers(local_endpoint, monkeypatch):
    h, request, op, calls, wakes, execute, _ = setup(local_endpoint, monkeypatch)
    start=dict(command='agent_turn',operation_ref=op,expected_step=-1,selection=None)
    pending=body(request('intake', start))
    assert pending['status']=='agent_pending' and calls==[] and len(wakes)==1
    assert body(request('intake',start))==pending and len(wakes)==1
    assert body(request('read',dict(command='agent_result',operation_ref=op)))==pending
    assert request('intake',dict(command='agent_execute',operation_ref=op,expected_step=-1))['statusCode']==400
    result=body(execute())
    assert result['status']=='agent_result' and len(calls)==1
    assert body(execute())['status']=='job_already_handled' and len(calls)==1
    assert body(request('read',dict(command='agent_result',operation_ref=op)))==result


def test_model_failure_is_persisted_and_explicit_retry_is_bounded(local_endpoint, monkeypatch):
    from skin_engine.kb_preview import member_agent
    h, request, op, calls, wakes, execute, _ = setup(local_endpoint, monkeypatch)
    def unavailable(packet): raise member_agent.AgentUnavailable('private provider exception')
    monkeypatch.setattr(member_agent,'invoke',unavailable)
    body(request('intake',dict(command='agent_turn',operation_ref=op,expected_step=-1,selection=None)))
    for attempt in range(3):
        assert body(execute(attempt))['status']=='job_failed'
        state=body(request('read',dict(command='agent_result',operation_ref=op)))
        assert state['status']=='agent_failed' and state['retryable']==(attempt<2)
        assert 'private' not in str(state)
        retry=request('intake',dict(command='agent_retry',operation_ref=op,expected_step=-1))
        assert retry['statusCode']==(200 if attempt<2 else 422)
    assert len(wakes)==3


def test_queue_ack_lost_and_worker_death_expire_without_duplicate_generation(local_endpoint, monkeypatch):
    h, request, op, calls, wakes, execute, config = setup(local_endpoint, monkeypatch)
    body(request('intake',dict(command='agent_turn',operation_ref=op,expected_step=-1,selection=None)))
    config['async']['queue_lease_seconds']=0
    state=body(request('read',dict(command='agent_result',operation_ref=op)))
    assert state['status']=='agent_failed'
    assert body(execute())['status']=='job_already_handled' and not calls
    body(request('intake',dict(command='agent_retry',operation_ref=op,expected_step=-1)))
    config['async']['queue_lease_seconds']=60
    # The stale first delivery cannot claim the new attempt.
    assert body(execute())['status']=='job_already_handled' and not calls
    assert body(execute(1))['status']=='agent_result' and len(calls)==1


def test_internal_event_context_cannot_leak_and_http_shape_cannot_spoof():
    from skin_engine.kb_preview import member_agent_jobs as jobs
    import json
    event=dict(source=jobs.SOURCE,job_ref='opaque',request=dict(rawPath='/api/v1/app/kb/intake',body=json.dumps({'command':'agent_execute'})))
    def handle(req):
        assert jobs.execution.get()=='opaque'
        return {'statusCode':200,'body':'personal response'}
    assert jobs.dispatch(event,handle)['body']=='{"job":"processed"}'
    assert jobs.execution.get() is None
    with pytest.raises(ValueError): jobs.dispatch({**event,'requestContext':{}},handle)


def test_wakeup_contains_only_fixed_command_and_uses_pinned_version():
    from skin_engine.kb_preview import member_agent_jobs as jobs
    from types import SimpleNamespace
    import json
    calls=[]
    class Client:
        def invoke(self,**kw):calls.append(kw);return {'StatusCode':202}
    context=SimpleNamespace(_function_arn='arn:aws:lambda:ap-northeast-2:000000000000:function:skinanalysis-public-poppy-auth:59')
    assert jobs.wake(lambda service:Client(),context,'synthetic-token',SimpleNamespace(operation_ref='review'),-1,'job')
    event=json.loads(calls[0]['Payload'])
    assert calls[0]['FunctionName']==context._function_arn and calls[0]['InvocationType']=='Event'
    assert set(event)=={'source','job_ref','request'}
    body=json.loads(event['request']['body'])
    assert body=={'version':'poppy-kb-member-v1','command':'agent_execute','operation_ref':'review','expected_step':-1}
    assert event['request']['headers']['content-type']=='application/json'


def test_cold_start_redirect_cannot_send_key_to_another_origin(monkeypatch):
    from skin_engine.kb_preview.member_agent import prepare_model,AgentUnavailable
    from urllib.error import HTTPError
    import urllib.request
    calls=[]
    class Transport:
        def open(self,request,timeout):
            calls.append(request.full_url)
            raise HTTPError(request.full_url,303,'redirect',{'Location':'https://other.example/models'},None)
    monkeypatch.setattr(urllib.request,'build_opener',lambda *args:Transport())
    with pytest.raises(AgentUnavailable): prepare_model('https://own.modal.run/v1','secret','model',1)
    assert calls==['https://own.modal.run/v1/models']


def test_actual_deployed_entry_preserves_private_execution_context(monkeypatch):
    from skin_engine import app_cli_entry,app_product_discovery_entry
    from skin_engine.kb_preview import member_agent_jobs as jobs
    from types import SimpleNamespace
    import json
    captured=[]
    class Client:
        def invoke(self,**kw):captured.append(json.loads(kw['Payload']));return {'StatusCode':202}
    assert jobs.wake(lambda service:Client(),SimpleNamespace(_function_arn='arn:aws:lambda:ap-northeast-2:000000000000:function:skinanalysis-public-poppy-auth:60'),
                     'synthetic',SimpleNamespace(operation_ref='opaque'),-1,'queued-ref')
    def original(request,context):
        assert jobs.execution.get()=='queued-ref'
        assert json.loads(request['body'])['command']=='agent_execute'
        return {'statusCode':200,'body':'private output must not leave worker'}
    monkeypatch.setattr(app_product_discovery_entry,'auth_handler',original)
    assert app_cli_entry.auth_handler(captured[0],object())=={'statusCode':200,'body':'{"job":"processed"}'}
    assert jobs.execution.get() is None
    with pytest.raises(ValueError):app_cli_entry.auth_handler({**captured[0],'requestContext':{}},object())
