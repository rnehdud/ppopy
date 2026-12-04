"""Owned TEST provider transports: fixed HTTPS, bounded body, no retry/redirect."""
import json
import re
import time
from threading import Lock
from types import SimpleNamespace
from urllib.parse import parse_qsl

from .config_loader import load
from .app_provider_http_contract import transport_policy


def _unique(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError('duplicate provider field')
        value[key] = item
    return value


def policy():
    p = load('app_withdrawal_provider_http')
    if (p['version'] != '1.0.0' or p['scope'] != 'sealed_TEST_provider_HTTP_candidate'
            or p['runtime_registered'] is not False or p['automatic_retries'] != 0
            or p['allow_redirects'] is not False or p['trust_environment_proxies'] is not False
            or p['timeout_seconds'] != 3 or p['maximum_calls'] != 12
            or p['maximum_request_bytes'] != 8192 or p['maximum_key_response_bytes'] != 65536
            or p['maximum_oauth_response_bytes'] != 16384 or p['maximum_unlink_response_bytes'] != 4096
            or p['urls'] != dict(apple_keys='https://appleid.apple.com/auth/keys',
                google_certificates='https://www.googleapis.com/oauth2/v1/certs',
                apple_exchange='https://appleid.apple.com/auth/token', apple_revoke='https://appleid.apple.com/auth/revoke',
                google_exchange='https://oauth2.googleapis.com/token', google_revoke='https://oauth2.googleapis.com/revoke',
                kakao_verify='https://kapi.kakao.com/v1/user/access_token_info',
                kakao_unlink='https://kapi.kakao.com/v1/user/unlink')):
        raise ValueError('bounded provider HTTP policy required')
    common=transport_policy()
    if any(p.get(key)!=value for key,value in common.items() if key not in {'version','scope'}):
        raise ValueError('TEST and shared provider wire contracts differ')
    return p


class _BoundedProviderHTTP:
    """Shared fixed wire behavior; subclasses own admission, not request JSON."""
    def _initialize_transport(self):
        self._calls, self._lock = 0, Lock()

    def _require_active(self):
        raise NotImplementedError

    def _policy(self):
        raise NotImplementedError

    def __repr__(self):
        return '<WithdrawalProviderHTTP redacted>'

    def _send(self, key, *, headers=None, data=None):
        self._require_active()
        p = self._policy()
        method = 'GET' if key in {'apple_keys', 'google_certificates', 'kakao_verify'} else 'POST'
        maximum = (p['maximum_key_response_bytes'] if key in {'apple_keys', 'google_certificates'}
            else p['maximum_unlink_response_bytes'] if key == 'kakao_unlink' else p['maximum_oauth_response_bytes'])
        with self._lock:
            if self._calls >= p['maximum_calls']:
                raise RuntimeError('provider HTTP budget exhausted')
            self._calls += 1
        try:
            import requests
            from requests.adapters import HTTPAdapter
            started = time.monotonic()
            with requests.Session() as session:
                session.trust_env = False
                session.mount('https://', HTTPAdapter(max_retries=0))
                with session.request(method, p['urls'][key], headers=headers, data=data,
                        timeout=p['timeout_seconds'], allow_redirects=False, stream=True) as response:
                    if 300 <= response.status_code < 400:
                        raise RuntimeError('provider redirect rejected')
                    content = bytearray()
                    for part in response.iter_content(chunk_size=4096):
                        content.extend(part)
                        if len(content) > maximum or time.monotonic() - started > p['timeout_seconds']:
                            raise RuntimeError('provider response limit exceeded')
                    result = SimpleNamespace(status_code=response.status_code, content=bytes(content))
            self._require_active()
            return result
        except Exception:
            raise RuntimeError('provider HTTP unconfirmed') from None

    def apple_keys(self):
        r = self._send('apple_keys', headers={'Accept': 'application/json'})
        if r.status_code != 200:
            raise RuntimeError('Apple signing keys unavailable')
        try:
            value = json.loads(r.content, object_pairs_hook=_unique)
            if type(value) is not dict or type(value.get('keys')) is not list:
                raise ValueError()
            return value
        except Exception:
            raise RuntimeError('Apple signing keys unavailable') from None

    def google_certificates(self, url, method='GET', body=None, headers=None, **kwargs):
        # google-auth's default PEM endpoint avoids its separate JWK URL loader.
        if url != self._policy()['urls']['google_certificates'] or method != 'GET' or body is not None or headers:
            raise ValueError('fixed Google certificate request required')
        r = self._send('google_certificates')
        if r.status_code == 200:
            try:
                value = json.loads(r.content, object_pairs_hook=_unique)
                if (type(value) is not dict or not value or 'keys' in value
                        or not all(type(v) is str and v.startswith('-----BEGIN CERTIFICATE-----') for v in value.values())):
                    raise ValueError()
            except Exception:
                raise RuntimeError('Google signing keys unavailable') from None
        return SimpleNamespace(status=r.status_code, data=r.content, headers={})

    def oauth(self, url, *, headers, data, timeout, allow_redirects):
        p = self._policy()
        keys = {p['urls'][k]: k for k in ('apple_exchange', 'apple_revoke', 'google_exchange', 'google_revoke')}
        if (url not in keys or timeout != p['timeout_seconds'] or allow_redirects is not False
                or headers != {'Content-Type': 'application/x-www-form-urlencoded', 'Accept': 'application/json'}
                or type(data) is not bytes or not 0 < len(data) <= p['maximum_request_bytes']):
            raise ValueError('fixed provider form request required')
        key = keys[url]
        expected = {'apple_exchange': {'client_id', 'client_secret', 'code', 'grant_type'},
            'apple_revoke': {'client_id', 'client_secret', 'token', 'token_type_hint'},
            'google_exchange': {'client_id', 'client_secret', 'code', 'grant_type', 'redirect_uri'},
            'google_revoke': {'token'}}[key]
        try:
            pairs = parse_qsl(data.decode('ascii'), keep_blank_values=True, strict_parsing=True)
            if len(pairs) != len(expected) or {k for k, _ in pairs} != expected:
                raise ValueError()
        except Exception:
            raise ValueError('fixed provider form request required') from None
        return self._send(key, headers=headers, data=data)

    def kakao_verify(self, url, *, headers, timeout, allow_redirects):
        return self._kakao('kakao_verify', url, headers=headers, timeout=timeout, allow_redirects=allow_redirects)

    def kakao_unlink(self, url, *, headers, data, timeout, allow_redirects):
        if data != b'' or type(headers) is not dict:
            raise ValueError('empty same-user Kakao unlink form required')
        headers = dict(headers)
        if headers.pop('Content-Type', None) != 'application/x-www-form-urlencoded;charset=utf-8':
            raise ValueError('Kakao unlink form content type required')
        return self._kakao('kakao_unlink', url, headers=headers, timeout=timeout, allow_redirects=allow_redirects)

    def kakao_admin_unlink(self,url,*,headers,data,timeout,allow_redirects):
        """Distinct fixed form for the encrypted original app user ID only."""
        p=self._policy()
        if (url!=p['urls']['kakao_unlink'] or timeout!=p['timeout_seconds'] or allow_redirects is not False
                or type(headers) is not dict or set(headers)!={'Authorization','Accept','Content-Type'}
                or headers['Accept']!='application/json'
                or headers['Content-Type']!='application/x-www-form-urlencoded;charset=utf-8'
                or type(headers['Authorization']) is not str
                or re.fullmatch(r'KakaoAK [A-Za-z0-9_-]{16,256}',headers['Authorization']) is None
                or type(data) is not bytes or not 0<len(data)<=p['maximum_request_bytes']):
            raise ValueError('fixed original Kakao admin form required')
        try:
            pairs=parse_qsl(data.decode('ascii'),keep_blank_values=True,strict_parsing=True)
            fields=dict(pairs)
            if (len(pairs)!=2 or set(fields)!={'target_id_type','target_id'}
                    or fields['target_id_type']!='user_id'
                    or re.fullmatch('[1-9][0-9]{0,18}',fields['target_id']) is None
                    or int(fields['target_id'])>=2**63):raise ValueError()
        except Exception:raise ValueError('fixed original Kakao admin target required') from None
        return self._send('kakao_unlink',headers=headers,data=data)

    def _kakao(self, key, url, *, headers, timeout, allow_redirects):
        p = self._policy()
        if (url != p['urls'][key] or timeout != p['timeout_seconds'] or allow_redirects is not False
                or type(headers) is not dict or set(headers) != {'Authorization', 'Accept'}
                or headers['Accept'] != 'application/json' or type(headers['Authorization']) is not str
                or not headers['Authorization'].startswith('Bearer ')
                or not 1 <= len(headers['Authorization']) <= p['maximum_request_bytes']
                or '\r' in headers['Authorization'] or '\n' in headers['Authorization']):
            raise ValueError('fixed Kakao same-user bearer request required')
        if key == 'kakao_unlink':
            headers = dict(headers, **{'Content-Type': 'application/x-www-form-urlencoded;charset=utf-8'})
        return self._send(key, headers=headers, data=b'' if key == 'kakao_unlink' else None)


class WithdrawalProviderHTTP(_BoundedProviderHTTP):
    """Existing sealed TEST admission, unchanged by the shared transport seam."""
    def __init__(self, *, context):
        from .app_withdrawal_test_request_context import WithdrawalTestRequestContext
        if type(context) is not WithdrawalTestRequestContext:
            raise ValueError('sealed member context required')
        context.require_provider_admission()
        self._context=context
        self._initialize_transport()

    def _require_active(self):
        self._context.require_active_request()
        self._context.require_provider_admission()

    def _policy(self):
        return policy()
