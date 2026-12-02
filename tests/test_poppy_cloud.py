import io
import json
import os
from email.message import Message
from urllib.error import HTTPError, URLError

import pytest

from tools.poppy_cloud import ApiError, Client, NoRedirect, POLICY, main, private_export


TOKEN = 'synthetic_' + 't' * 34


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
