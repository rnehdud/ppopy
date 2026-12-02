import io
import json
import os
from email.message import Message
from urllib.error import HTTPError, URLError

import pytest

from tools.poppy_cloud import ApiError, Client, NoRedirect, POLICY, main, private_export, correct_answer


TOKEN = 'synthetic_' + 't' * 34
OPERATION = 'sha256:' + 'a' * 64


class Response(io.BytesIO):
    def __init__(self, body, content_type='application/json'):
        super().__init__(body if isinstance(body, bytes) else json.dumps(body).encode())
        self.headers = Message()
        self.headers['Content-Type'] = content_type


class Transport:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def open(self, request, timeout):
        self.calls.append((request, timeout))
        result = self.responses.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


@pytest.mark.parametrize('url', [
    'http://api.example.test', 'https://user:pass@api.example.test',
    'https://api.example.test/api', 'https://api.example.test?token=secret',
    'https://api.example.test#secret', 'https://api.example.test:80',
    'https://api.example.test:invalid', 'https://api.example.test\\@elsewhere.test',
    'https://api.example.test\n', 'https://api.example.test?', 'https://api.example.test#',
])
def test_reject_unsafe_origin_before_network(url):
    transport = Transport()
    with pytest.raises(ValueError):
        Client(url, TOKEN, opener=transport)
    assert not transport.calls


def test_existing_cloud_wire_contract_and_no_token_repr():
    transport = Transport(Response({'records': []}))
    client = Client('https://api.example.test', TOKEN, opener=transport)
    assert TOKEN not in repr(client)
    assert client.call('read', {'command': 'list'}) == {'records': []}
    request, timeout = transport.calls[0]
    assert request.full_url == 'https://api.example.test/api/v1/app/kb/read'
    assert request.method == 'POST'
    assert request.get_header('Authorization') == 'Bearer ' + TOKEN
    assert json.loads(request.data) == {'command': 'list', 'version': 'poppy-kb-member-v1'}
    assert timeout == POLICY['request_timeout_seconds']


def test_session_receipt_is_not_fabricated_identity():
    receipt = {'active': True, 'sensitive_notice_version': 'synthetic-version'}
    client = Client('https://api.example.test', TOKEN, opener=Transport(Response(receipt)))
    assert client.call('session') == receipt


@pytest.mark.parametrize('error', [URLError('contains-secret'), TimeoutError('contains-secret')])
def test_uncertain_write_is_never_retried(error):
    transport = Transport(error)
    with pytest.raises(ApiError, match='outcome_unconfirmed') as caught:
        Client('https://api.example.test', TOKEN, opener=transport).call('intake', {'command': 'finish'})
    assert len(transport.calls) == 1
    assert 'contains-secret' not in str(caught.value)


def test_error_body_cannot_echo_sensitive_data():
    response = Response({'code': TOKEN, 'message': 'private answer'})
    error = HTTPError('https://api.example.test', 401, 'private answer', response.headers, response)
    transport = Transport(error)
    with pytest.raises(ApiError) as caught:
        Client('https://api.example.test', TOKEN, opener=transport).call('session')
    assert str(caught.value) == 'HTTP 401: api_request_failed'


def test_redirects_never_forward_credentials():
    assert NoRedirect().redirect_request(None, None, 302, 'Found', {}, 'https://elsewhere.test') is None
    response = Response({}, 'text/html')
    transport = Transport(HTTPError('https://api.example.test', 302, 'Found', response.headers, response))
    with pytest.raises(ApiError) as caught:
        Client('https://api.example.test', TOKEN, opener=transport).call('session')
    assert caught.value.status == 302 and len(transport.calls) == 1


@pytest.mark.parametrize('response', [
    Response(b'{"active":true,"active":false}'),
    Response(b'{"value":NaN}'), Response(b'<html>unexpected</html>', 'text/html'),
    Response(b' ' * (POLICY['max_response_bytes'] + 1)),
])
def test_invalid_response_fails_closed(response):
    with pytest.raises(ValueError):
        Client('https://api.example.test', TOKEN, opener=Transport(response)).call('session')


def test_acknowledged_logout_forgets_client_credential():
    transport = Transport(Response({'revoked': True}))
    client = Client('https://api.example.test', TOKEN, opener=transport)
    assert client.call('logout') == {'revoked': True}
    with pytest.raises(ValueError, match='logged out'):
        client.call('portfolio')
    assert len(transport.calls) == 1


def test_unknown_logout_outcome_is_not_success():
    transport = Transport(Response({'revoked': False}))
    with pytest.raises(ApiError, match='logout_not_confirmed'):
        Client('https://api.example.test', TOKEN, opener=transport).call('logout')


@pytest.mark.parametrize('outcome', ['rejected', 'still_accepted', 'network_unknown'])
def test_logout_check_uses_previous_bearer_and_clears_vault_after_ack(monkeypatch,capsys,outcome):
    from types import SimpleNamespace
    import tools.poppy_cloud as module
    import tools.poppy_credentials as credentials
    def unauthorized():
        response=Response({'code':'session_required'})
        return HTTPError('https://api.example.test',401,'Unauthorized',response.headers,response)
    second=unauthorized() if outcome=='rejected' else (Response({'private':'must not print'})
             if outcome=='still_accepted' else URLError('private diagnostic'))
    transport=Transport(Response({'revoked':True}),second,unauthorized());cleared=[]
    monkeypatch.setattr(module,'build_opener',lambda *args:transport)
    monkeypatch.setattr(credentials,'SessionVault',lambda origin:SimpleNamespace(load=lambda:TOKEN,clear=lambda:cleared.append(True)))
    assert main(['--url','https://api.example.test','logout-check'])==(0 if outcome=='rejected' else 2)
    output=capsys.readouterr();receipt=json.loads(output.out)
    assert receipt['logout_acknowledged'] is True
    assert receipt['old_session_rejected'] is (outcome=='rejected')
    assert cleared==[True] and len(transport.calls)==3
    assert [r.method for r,_ in transport.calls]==['DELETE','GET','GET']
    assert all(r.get_header('Authorization')=='Bearer '+TOKEN for r,_ in transport.calls)
    assert TOKEN not in output.out and 'private' not in output.out and not output.err


def test_logout_check_never_replays_uncertain_revocation(monkeypatch,capsys):
    from types import SimpleNamespace
    import tools.poppy_cloud as module
    import tools.poppy_credentials as credentials
    transport=Transport(TimeoutError('private diagnostic'));cleared=[]
    monkeypatch.setattr(module,'build_opener',lambda *args:transport)
    monkeypatch.setattr(credentials,'SessionVault',lambda origin:SimpleNamespace(load=lambda:TOKEN,clear=lambda:cleared.append(True)))
    assert main(['--url','https://api.example.test','logout-check'])==1
    assert len(transport.calls)==1 and cleared==[]
    assert 'outcome_unconfirmed' in capsys.readouterr().err


def test_exact_write_payload_no_answers_generated():
    payload = {'expected_revision': 3, 'portfolio': {'synthetic': 'unmodified'}}
    transport = Transport(Response({'saved': True}))
    Client('https://api.example.test', TOKEN, opener=transport).call('save-portfolio', payload)
    assert json.loads(transport.calls[0][0].data) == payload
    assert transport.calls[0][0].method == 'PUT'
    assert transport.calls[0][0].get_header('Accept') == 'application/json; portfolio=1.3.0'


def test_stale_revision_is_reported_without_retry_or_overwrite():
    response = Response({'code':'revision_conflict'})
    transport = Transport(HTTPError('https://api.example.test',409,'Conflict',response.headers,response))
    with pytest.raises(ApiError) as caught:
        Client('https://api.example.test',TOKEN,opener=transport).call('save-portfolio',{'expected_revision':1,'portfolio':{}})
    assert caught.value.status==409 and caught.value.code=='revision_conflict'
    assert len(transport.calls)==1


def correction_fixture():
    payload = {'operation_ref': OPERATION, 'step': 3, 'path': 'synthetic.answer', 'value': 'skip'}
    current = {'operation_ref': OPERATION, 'step': 3, 'status': 'ready',
               'answer_controls': [{'path': 'synthetic.answer', 'options': ['yes', 'no', 'skip']}]}
    return payload, current


def test_correction_uses_current_answer_control_and_preserves_step():
    payload, current = correction_fixture()
    transport = Transport(Response(current), Response({'status': 'ready', 'step': 4}))
    assert correct_answer(Client('https://api.example.test', TOKEN, opener=transport), payload)['step'] == 4
    assert [json.loads(r.data)['command'] for r, _ in transport.calls] == ['session', 'answer']
    assert json.loads(transport.calls[1][0].data) == {**payload, 'command': 'answer', 'version': POLICY['kb_version']}


@pytest.mark.parametrize('case', ['stale', 'completed', 'pending', 'other_review', 'not_revisable', 'invalid_choice', 'duplicate_control'])
def test_invalid_correction_reads_but_never_writes(case):
    payload, current = correction_fixture()
    if case == 'stale': current['step'] = 4
    elif case == 'completed': current['status'] = 'completed'
    elif case == 'pending': current['status'] = 'selection_pending'
    elif case == 'other_review': current['operation_ref'] = 'sha256:' + 'b' * 64
    elif case == 'not_revisable':
        current['display'] = {'questions': current['answer_controls']}
        current['answer_controls'] = []
    elif case == 'invalid_choice': payload['value'] = 'invented'
    else: current['answer_controls'] *= 2
    transport = Transport(Response(current))
    with pytest.raises(ApiError, match='correction_not_sent'):
        correct_answer(Client('https://api.example.test', TOKEN, opener=transport), payload)
    assert len(transport.calls) == 1 and transport.calls[0][0].full_url.endswith('/kb/read')


@pytest.mark.parametrize('failure', ['race', 'timeout'])
def test_correction_write_failure_is_not_replayed(failure):
    payload, current = correction_fixture()
    response = Response({'code': 'review_changed'})
    error = (HTTPError('https://api.example.test', 409, 'Conflict', response.headers, response)
             if failure == 'race' else TimeoutError('private input'))
    transport = Transport(Response(current), error)
    with pytest.raises(ApiError) as caught:
        correct_answer(Client('https://api.example.test', TOKEN, opener=transport), payload)
    assert len(transport.calls) == 2
    assert caught.value.code == 'review_changed' if failure == 'race' else 'outcome_unconfirmed' in caught.value.code


@pytest.mark.parametrize('command,wire', [('draft','draft'), ('active','active'), ('summaries','list_summaries'), ('resume','session')])
def test_review_navigation_only_reads(monkeypatch, capsys, command, wire):
    import tools.poppy_cloud as module
    transport = Transport(Response({'status':'synthetic'}))
    monkeypatch.setenv('SYNTHETIC_POPPY_TOKEN', TOKEN)
    monkeypatch.setattr(module, 'build_opener', lambda *args: transport)
    args = ['--url','https://api.example.test','--token-env','SYNTHETIC_POPPY_TOKEN',command]
    if command == 'resume': args.append(OPERATION)
    assert main(args) == 0
    assert len(transport.calls) == 1 and transport.calls[0][0].full_url.endswith('/kb/read')
    assert json.loads(transport.calls[0][0].data)['command'] == wire
    assert TOKEN not in capsys.readouterr().out


def test_correct_answer_cli_reads_private_file_without_printing_input(monkeypatch, tmp_path, capsys):
    import tools.poppy_cloud as module
    payload, current = correction_fixture()
    source = tmp_path/'correction.json'; source.write_text(json.dumps(payload))
    transport = Transport(Response(current), Response({'status':'ready','step':4}))
    monkeypatch.setenv('SYNTHETIC_POPPY_TOKEN', TOKEN)
    monkeypatch.setattr(module, 'build_opener', lambda *args: transport)
    assert main(['--url','https://api.example.test','--token-env','SYNTHETIC_POPPY_TOKEN',
                 'correct-answer','--json',str(source)]) == 0
    output = capsys.readouterr()
    assert 'synthetic.answer' not in output.out and TOKEN not in output.out and not output.err


def test_catalog_and_external_search_routes_are_distinct():
    transport=Transport(Response({'candidates':[]}),Response({'candidates':[]}))
    client=Client('https://api.example.test',TOKEN,opener=transport)
    client.call('search-catalog',{'version':'catalog-synthetic','query':'합성 제품'})
    client.call('search-web',{'version':'web-synthetic','query':'합성 제품'})
    assert [r.full_url.rsplit('/',1)[-1] for r,_ in transport.calls]==['search','web-candidates']


@pytest.mark.skipif(os.name != 'posix', reason='POSIX export only; Windows is explicitly rejected')
def test_export_permissions_and_no_overwrite(tmp_path):
    path = tmp_path / 'result.json'
    private_export(path, {'synthetic': True})
    assert path.stat().st_mode & 0o777 == 0o600
    with pytest.raises(FileExistsError):
        private_export(path, {'replacement': True})
    assert json.loads(path.read_text()) == {'synthetic': True}


def test_windows_export_is_not_claimed_secure(monkeypatch, tmp_path):
    monkeypatch.setattr(os, 'name', 'nt')
    with pytest.raises(ValueError, match='POSIX'):
        private_export(tmp_path / 'result.json', {})


def test_cli_does_not_print_credential_errors(monkeypatch, capsys):
    monkeypatch.setenv('SYNTHETIC_POPPY_TOKEN', 'secret-invalid-token')
    assert main(['--url', 'https://api.example.test', '--token-env', 'SYNTHETIC_POPPY_TOKEN', 'session']) == 1
    assert 'secret-invalid-token' not in capsys.readouterr().err


def saving_args(tmp_path):
    body=tmp_path/'input.json';body.write_text(json.dumps({'expected_revision':1,'portfolio':{'synthetic':True}}))
    target=tmp_path/'result.json'
    return target,['--url','https://api.example.test','--token-env','SYNTHETIC_POPPY_TOKEN',
        '--output',str(target),'save-portfolio','--json',str(body)]


def test_windows_output_rejection_precedes_write_request(monkeypatch,tmp_path,capsys):
    import tools.poppy_cloud as module
    target,args=saving_args(tmp_path);transport=Transport(Response({'saved':True,'revision':2}))
    monkeypatch.setenv('SYNTHETIC_POPPY_TOKEN',TOKEN)
    monkeypatch.setattr(module,'export_supported',lambda:False)
    monkeypatch.setattr(module,'build_opener',lambda *args:transport)
    assert main(args)==1
    assert transport.calls==[] and not target.exists()
    assert 'no API request was sent' in capsys.readouterr().err


@pytest.mark.skipif(os.name!='posix',reason='POSIX staged output test; Windows rejection tested separately')
@pytest.mark.parametrize('failure',['exists','unwritable','link_unsupported'])
def test_output_preflight_failures_make_zero_api_calls(monkeypatch,tmp_path,capsys,failure):
    import tools.poppy_cloud as module
    target,args=saving_args(tmp_path);transport=Transport(Response({'saved':True,'revision':2}))
    monkeypatch.setenv('SYNTHETIC_POPPY_TOKEN',TOKEN);monkeypatch.setattr(module,'build_opener',lambda *args:transport)
    if failure=='exists':target.write_text('original')
    elif failure=='unwritable':
        monkeypatch.setattr(module.tempfile,'mkstemp',lambda **kw:(_ for _ in ()).throw(PermissionError('private path')))
    else:monkeypatch.setattr(module.os,'link',lambda *args:(_ for _ in ()).throw(OSError('private path')))
    assert main(args)==1 and transport.calls==[]
    assert 'no API request was sent' in capsys.readouterr().err
    assert not list(tmp_path.glob('.poppy-*'))


@pytest.mark.skipif(os.name!='posix',reason='POSIX publication race; Windows rejection tested separately')
def test_successful_server_write_then_output_race_is_distinct_and_never_replayed(monkeypatch,tmp_path,capsys):
    import tools.poppy_cloud as module
    target,args=saving_args(tmp_path)
    class Race(Transport):
        def open(self,*args,**kw):
            target.write_text('concurrent file')
            return super().open(*args,**kw)
    transport=Race(Response({'saved':True,'revision':2,'private_result':'must not leak'}))
    monkeypatch.setenv('SYNTHETIC_POPPY_TOKEN',TOKEN);monkeypatch.setattr(module,'build_opener',lambda *args:transport)
    assert main(args)==3 and len(transport.calls)==1
    assert target.read_text()=='concurrent file'
    captured=capsys.readouterr()
    assert captured.out=='' and 'API response received' in captured.err and 'Do not resubmit' in captured.err
    assert 'must not leak' not in captured.err and TOKEN not in captured.err
    assert not list(tmp_path.glob('.poppy-*'))


@pytest.mark.skipif(os.name!='posix',reason='POSIX staged output; Windows rejection tested separately')
def test_failed_network_leaves_no_export_and_no_retry(monkeypatch,tmp_path,capsys):
    import tools.poppy_cloud as module
    target,args=saving_args(tmp_path);transport=Transport(TimeoutError('secret diagnostic'))
    monkeypatch.setenv('SYNTHETIC_POPPY_TOKEN',TOKEN);monkeypatch.setattr(module,'build_opener',lambda *args:transport)
    assert main(args)==1 and len(transport.calls)==1
    assert not target.exists() and not list(tmp_path.glob('.poppy-*'))
    assert 'secret diagnostic' not in capsys.readouterr().err


def test_acknowledged_logout_with_vault_cleanup_failure_is_not_reported_as_api_failure(monkeypatch,capsys):
    import tools.poppy_cloud as module
    import tools.poppy_credentials as credentials
    class Vault:
        def __init__(self,origin):pass
        def load(self):return TOKEN
        def clear(self):raise ValueError('private vault error')
    transport=Transport(Response({'revoked':True}))
    monkeypatch.setattr(credentials,'SessionVault',Vault);monkeypatch.setattr(module,'build_opener',lambda *args:transport)
    assert main(['--url','https://api.example.test','logout'])==3 and len(transport.calls)==1
    assert 'API response received' in capsys.readouterr().err


def test_unreadable_response_after_write_is_explicitly_unconfirmed():
    transport=Transport(Response(b'{"saved":true,broken'))
    with pytest.raises(ApiError,match='outcome_unconfirmed'):
        Client('https://api.example.test',TOKEN,opener=transport).call('save-portfolio',{'expected_revision':1,'portfolio':{}})
    assert len(transport.calls)==1
