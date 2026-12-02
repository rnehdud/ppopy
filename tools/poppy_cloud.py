"""HTTPS client for the existing Ppopy member API; never uses the synthetic DB.

This transport is also usable by the mirror process. Account authentication /
device pairing is a separate layer: possession of AWS IAM keys is not login.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager,ExitStack
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


ROOT = Path(__file__).resolve().parents[1]
POLICY = json.loads((ROOT / 'skin_engine/config/poppy_cloud_client.json').read_text())
TOKEN = re.compile(r'[A-Za-z0-9_-]{32,200}\Z')
ERROR_CODES = frozenset(('session_required', 'member_session_required', 'invalid_kb_read',
                        'invalid_contract', 'invalid_request', 'temporarily_unavailable',
                        'service_unavailable', 'public_work_paused', 'session_database_resuming',
                        'revision_conflict', 'invalid_kb_input', 'member_required',
                        'invalid_portfolio', 'auth_database_resuming',
                        'invalid_kb_choice', 'review_changed'))


class ApiError(ValueError):
    """Safe diagnostic: never retain a raw response, token or request body."""
    def __init__(self, status: int | None, code: str):
        self.status, self.code = status, code
        super().__init__(f'HTTP {status}: {code}' if status else code)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate JSON key')
        result[key] = value
    return result


def parse_json(raw):
    return json.loads(raw, object_pairs_hook=_object,
                      parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Non-finite JSON')))


def export_supported():
    return os.name=='posix'


@contextmanager
def prepared_export(path):
    """Check support/path and stage a private file BEFORE any API request.

    Final linking can still fail (e.g. a concurrent writer creates the target).
    The caller must distinguish that failure from the already received API reply.
    """
    if not export_supported():
        raise ValueError('Private file export requires POSIX permissions; use stdout in a protected environment.')
    path = Path(path)
    if os.path.lexists(path):raise FileExistsError('Output already exists')
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.poppy-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            os.fchmod(stream.fileno(),0o600)
            os.fsync(stream.fileno())
            # Verify this destination filesystem supports the atomic link used
            # for no-overwrite publication, without creating the requested file.
            probe=temporary+'.probe'
            os.link(temporary,probe)
            os.unlink(probe)
            used=False
            def write(value):
                nonlocal used
                if used:raise ValueError('Output can only be published once')
                used=True
                json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
                stream.write('\n');stream.flush();os.fsync(stream.fileno())
                os.link(temporary,path)
            yield write
    finally:
        os.unlink(temporary)


def private_export(path,value):
    """POSIX atomic no-overwrite export. No Windows permission claim."""
    with prepared_export(path) as write:write(value)


def correct_answer(client, payload):
    """Correct only a currently revisable answer, using the server's current turn.

    Read first, but keep the caller's explicit step: never silently upgrade a
    stale edit. The server still arbitrates races between this read and write.
    Answers stay in a JSON file rather than shell-history arguments.
    """
    if (type(payload) is not dict or set(payload) != {'operation_ref', 'step', 'path', 'value'}
            or not isinstance(payload['operation_ref'], str)
            or not re.fullmatch(r'sha256:[a-f0-9]{64}', payload['operation_ref'])
            or type(payload['step']) is not int or not 0 <= payload['step'] < 2**31-1
            or not isinstance(payload['path'], str) or not isinstance(payload['value'], str)):
        raise ValueError('Exact correction fields required')
    current = client.call('read', {'command': 'session', 'operation_ref': payload['operation_ref']})
    if (not isinstance(current, dict) or current.get('status') != 'ready'
            or current.get('operation_ref') != payload['operation_ref']
            or type(current.get('step')) is not int or current['step'] != payload['step']):
        raise ApiError(None, 'correction_not_sent_read_current_review')
    controls = current.get('answer_controls')
    matches = ([q for q in controls if isinstance(q, dict) and q.get('path') == payload['path']]
               if isinstance(controls, list) else [])
    if (len(matches) != 1 or not isinstance(matches[0].get('options'), list)
            or payload['value'] not in matches[0]['options']):
        raise ApiError(None, 'correction_not_sent_select_current_answer_control')
    return client.call('intake', {'command': 'answer', **payload})


class Client:
    def __init__(self, base_url: str, token: str, *, opener=None):
        try:
            url = urlsplit(base_url)
            valid = (url.scheme == 'https' and url.hostname and not url.username and not url.password
                     and url.path in ('', '/') and not url.query and not url.fragment
                     and url.port in (None, 443) and not any(c.isspace() for c in base_url)
                     and not any(c in base_url for c in ('\\', '?', '#')))
        except ValueError:
            valid = False
        if not valid:
            raise ValueError('Use an explicit HTTPS API origin without a path, credentials, query or fragment.')
        if not isinstance(token, str) or not TOKEN.fullmatch(token):
            raise ValueError('A valid Ppopy user session is required; AWS credentials cannot be used here.')
        self.base = base_url.rstrip('/')
        self._token = token
        self.http = opener or build_opener(ProxyHandler({}), NoRedirect())

    def __repr__(self):
        return '<PoppyCloudClient credentials=redacted>'

    def call(self, action: str, payload=None):
        if action not in POLICY['routes']:
            raise ValueError('Unknown member API action')
        if not self._token:
            raise ValueError('This client has logged out')
        route = POLICY['routes'][action]
        if route['method'] in ('GET', 'DELETE') and payload is not None:
            raise ValueError('This action does not accept a body')
        if action in ('read', 'intake'):
            if not isinstance(payload, dict) or ('version' in payload and payload['version'] != POLICY['kb_version']):
                raise ValueError('An exact member KB command is required')
            payload = {**payload, 'version': POLICY['kb_version']}
        wire = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode() if payload is not None else None
        if wire is not None and len(wire) > POLICY['max_request_bytes']:
            raise ValueError('Request exceeds the member API limit')
        req = Request(self.base + route['path'], data=wire, method=route['method'], headers={
            'Authorization': 'Bearer ' + self._token,
            'Accept': POLICY['portfolio_accept'] if action in ('portfolio','save-portfolio') else 'application/json',
            'Content-Type': 'application/json', 'Cache-Control': 'no-store'})
        try:
            with self.http.open(req, timeout=POLICY['request_timeout_seconds']) as response:
                result = self._read(response)
        except HTTPError as exc:
            # No raw service message: it could echo submitted data or credentials.
            with exc:
                code = 'api_request_failed'
                try:
                    result = self._read(exc)
                    candidate = result.get('code', result.get('error')) if isinstance(result, dict) else None
                    if isinstance(candidate, dict):
                        candidate = candidate.get('code')
                    if isinstance(candidate, str) and candidate in ERROR_CODES:
                        code = candidate
                except (ValueError, UnicodeError):
                    pass
            raise ApiError(exc.code, code) from None
        except (URLError, TimeoutError, OSError):
            raise ApiError(None, 'connection_failed_outcome_unconfirmed_do_not_automatically_repeat_writes') from None
        except (ValueError,UnicodeError):
            raise ApiError(None,'invalid_api_response_outcome_unconfirmed_do_not_automatically_repeat_writes') from None
        if action == 'logout':
            if result != {'revoked': True}:
                raise ApiError(None, 'logout_not_confirmed')
            self._token = None
        return result

    @staticmethod
    def _read(response):
        if response.headers.get_content_type() != 'application/json':
            raise ValueError('Expected a JSON API response')
        raw = response.read(POLICY['max_response_bytes'] + 1)
        if len(raw) > POLICY['max_response_bytes']:
            raise ValueError('API response exceeds the configured limit')
        return parse_json(raw)


def verify_logout(client, token):
    """Revoke once, then test the original bearer without exporting it."""
    client.call('logout')
    original = Client(client.base, token, opener=client.http)
    checks = []
    for action in ('whoami', 'portfolio'):
        try:
            original.call(action)
        except ApiError as error:
            checks.append({'action': action, 'status': error.status,
                           'rejected': error.status == 401, 'code': error.code})
        else:
            checks.append({'action': action, 'status': None, 'rejected': False,
                           'code': 'old_session_still_accepted'})
    return {'logout_acknowledged': True,
            'old_session_rejected': all(check['rejected'] for check in checks),
            'checks': checks}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', required=True, help='Explicit AWS-backed Ppopy HTTPS API origin')
    credentials = parser.add_mutually_exclusive_group()
    credentials.add_argument('--token-env', help='Environment variable containing an existing user session')
    credentials.add_argument('--token-stdin', action='store_true', help='Read an existing user session from stdin')
    parser.add_argument('--output', type=Path, help='New private JSON file; never overwrites an existing file')
    commands = parser.add_subparsers(dest='command', required=True)
    login = commands.add_parser('login', help='Use the system browser, then keep the session in the OS credential vault')
    login.add_argument('--profile', type=Path, help='Reviewed deployment login profile; default is disabled')
    for command in ('session', 'whoami', 'portfolio', 'history', 'logout', 'logout-check', 'draft', 'active', 'summaries'):
        commands.add_parser(command)
    show = commands.add_parser('show')
    show.add_argument('operation_ref')
    resume = commands.add_parser('resume', help='Read the current server turn; never replays a pending answer')
    resume.add_argument('operation_ref')
    for command in ('read', 'intake', 'save-portfolio', 'correct-answer'):
        sub = commands.add_parser(command)
        sub.add_argument('--json', type=Path, required=True, help='Exact app API payload; no fabricated answers')
    api = commands.add_parser('api', help='Call a named, versioned app API; no arbitrary routes')
    api.add_argument('action', choices=sorted(POLICY['routes']))
    api.add_argument('--json', type=Path, help='Exact app payload, including revision and consent where required')
    args = parser.parse_args(argv)
    resources=ExitStack()
    api_response_received=False
    output_preflight=False
    try:
        vault = None
        if args.command == 'login':
            from tools.poppy_browser_login import login as browser_login, PROFILE
            from tools.poppy_credentials import SessionVault
            if args.token_env or args.token_stdin or args.output:
                raise ValueError('Login uses the browser and OS vault only')
            vault = SessionVault(args.url)
            result = browser_login(args.url,profile_path=args.profile or PROFILE,save_session=vault.save)
            api_response_received=True
            print(json.dumps(result,ensure_ascii=False,indent=2))
            return 0
        write_output=None
        if args.output:
            output_preflight=True
            write_output=resources.enter_context(prepared_export(args.output))
            output_preflight=False
        if args.token_stdin:
            token = sys.stdin.readline(202).strip()
        elif args.token_env:
            token = os.environ.get(args.token_env, '')
        else:
            from tools.poppy_credentials import SessionVault
            vault = SessionVault(args.url)
            token = vault.load()
        client = Client(args.url, token)
        if args.command == 'logout-check':
            result = verify_logout(client, token)
        elif args.command in ('history', 'draft', 'active', 'summaries'):
            command = {'history': 'list', 'summaries': 'list_summaries'}.get(args.command, args.command)
            result = client.call('read', {'command': command})
        elif args.command in ('show', 'resume'):
            if not re.fullmatch(r'sha256:[a-f0-9]{64}', args.operation_ref):
                raise ValueError('Use the operation_ref returned by history')
            result = client.call('read', {'command': 'read' if args.command == 'show' else 'session',
                                          'operation_ref': args.operation_ref})
        else:
            payload = None
            if getattr(args, 'json', None) is not None:
                with args.json.open('rb') as stream:
                    raw = stream.read(POLICY['max_request_bytes'] + 1)
                if len(raw) > POLICY['max_request_bytes']:
                    raise ValueError('Input JSON exceeds the configured limit')
                payload = parse_json(raw)
            action = args.action if args.command == 'api' else args.command
            if action == 'correct-answer':
                result = correct_answer(client, payload)
            elif POLICY['routes'][action]['method'] in ('POST', 'PUT') and payload is None:
                raise ValueError('An explicit JSON request is required')
            else:
                result = client.call(action, payload)
        api_response_received=True
        if (args.command in ('logout','logout-check') or args.command=='api' and args.action=='logout') and vault:
            vault.clear()
        if args.output:
            write_output(result)
            print(str(args.output.resolve()))
        else:
            print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
        resources.close()
        return 2 if args.command == 'logout-check' and not result['old_session_rejected'] else 0
    except (ValueError, OSError) as exc:
        if api_response_received:
            print('API response received, but local output or credential cleanup failed. '
                  'Do not resubmit a write; read the server state first.',file=sys.stderr)
            return 3
        if output_preflight:
            print('Output is unsupported or unavailable; no API request was sent. '
                  'Use stdout on Windows or choose a new writable private destination.',file=sys.stderr)
            return 1
        # File/JSON failures also use fixed diagnostics; never print input text.
        print(str(exc) if isinstance(exc, ApiError) else 'Invalid input, API response or output destination.', file=sys.stderr)
        return 1
    finally:
        try:resources.close()
        except OSError:
            print('Private temporary-file cleanup failed; check the output directory.',file=sys.stderr)


if __name__ == '__main__':
    raise SystemExit(main())
