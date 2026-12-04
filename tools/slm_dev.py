"""Terminal client for the synthetic developer API (standard library only)."""
from __future__ import annotations

import argparse
import getpass
import json
import os
from pathlib import Path
import sys
import tempfile
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
import uuid

from tools.slm_dev_store import POLICY, ROOT


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def private_json(path, value, *, overwrite=True):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(prefix='.slm-dev-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write('\n')
        if overwrite:
            os.replace(tmp, path)
        else:
            os.link(tmp, path)  # Atomic no-overwrite export.
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


class Client:
    def __init__(self, base_url, session_file):
        parts = urlsplit(base_url)
        if (parts.scheme != 'http' or parts.hostname not in ('127.0.0.1', 'localhost', '::1')
                or parts.username or parts.password or parts.query or parts.fragment or parts.path not in ('', '/')):
            raise ValueError('Use a loopback HTTP URL; remote servers require an SSH local port forward.')
        self.base = base_url.rstrip('/')
        self.session_file = Path(session_file)
        self.session = json.loads(self.session_file.read_text()) if self.session_file.exists() else {}
        if self.session and self.session.get('base_url') != self.base:
            raise ValueError('This session file belongs to another API address; use --session-file.')
        self.http = build_opener(ProxyHandler({}), NoRedirect())

    def call(self, method, route, body=None, *, authenticated=True):
        headers = {'Content-Type': 'application/json'}
        if authenticated:
            token = self.session.get('token')
            if not token:
                raise ValueError('Run register and login first.')
            headers['Authorization'] = 'Bearer ' + token
        data = json.dumps(body).encode() if body is not None else None
        req = Request(self.base + route, data=data, headers=headers, method=method)
        try:
            with self.http.open(req, timeout=90) as response:
                return json.load(response)
        except HTTPError as exc:
            try:
                code = json.load(exc)['error']['code']
            except (ValueError, KeyError, TypeError):
                code = 'http_error'
            raise ValueError(f'HTTP {exc.code}: {code}') from None
        except (URLError, TimeoutError):
            raise ValueError('API connection failed. Check the server, port and /health. For writes, retry with the same --request-key.') from None

    def remember(self, **values):
        self.session.update(base_url=self.base, **values)
        private_json(self.session_file, self.session)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default=f"http://127.0.0.1:{POLICY['port']}")
    parser.add_argument('--session-file', type=Path, default=ROOT / 'outputs/slm-development-client/session.json')
    parser.add_argument('--output', type=Path, help='Write JSON to a new 0600 file instead of stdout')
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('health')
    for command in ('register', 'login'):
        sub = commands.add_parser(command)
        sub.add_argument('username', help='Synthetic account name beginning with dev-')
        sub.add_argument('--password-env', help='Environment variable containing the password; otherwise prompt securely')
    for command in ('me', 'logout', 'fixtures', 'export'):
        commands.add_parser(command)
    catalog = commands.add_parser('catalog')
    catalog.add_argument('query', nargs='?', default='')
    catalog.add_argument('--category', default='')
    history = commands.add_parser('history')
    history.add_argument('--limit', type=int, default=POLICY['history_page_size'])
    history.add_argument('--offset', type=int, default=0)
    for command in ('start', 'demo'):
        sub = commands.add_parser(command)
        sub.add_argument('--fixture', default='default')
        sub.add_argument('--app-context', type=Path, help='App-provided weather region JSON; no manual region selector')
        sub.add_argument('--goal', choices=['review', 'comfort', 'combination', 'detail'], default='review')
        sub.add_argument('--products', type=Path, help='JSON array of catalog product_id/version/schedule')
        sub.add_argument('--request-key', default=None)
    for command in ('show', 'context', 'answer', 'stop'):
        sub = commands.add_parser(command)
        sub.add_argument('--review', help='Review ID; defaults to the last started review')
        if command in ('answer', 'stop'):
            sub.add_argument('--request-key', default=None)
            sub.add_argument('--revision', type=int, help='Expected persisted revision; defaults to latest')
        if command == 'answer':
            sub.add_argument('choice', help='Exact choice ID from show')
            sub.add_argument('--question', help='Exact question ID for a previous-answer correction')
    args = parser.parse_args(argv)
    try:
        client = Client(args.url, args.session_file)
        command = args.command
        if command == 'health':
            result = client.call('GET', '/health', authenticated=False)
        elif command in ('register', 'login'):
            if args.output:
                raise ValueError('Credential commands do not export responses.')
            password = os.environ.get(args.password_env) if args.password_env else getpass.getpass('개발 계정 비밀번호 (12자 이상): ')
            if not password:
                raise ValueError('Password is empty or the environment variable is unset.')
            route = '/dev/v1/users' if command == 'register' else '/dev/v1/sessions'
            result = client.call('POST', route, {'username': args.username, 'password': password}, authenticated=False)
            if command == 'login':
                client.session = {}
                client.remember(**result)
                result = {k: v for k, v in result.items() if k != 'token'}
        elif command == 'logout':
            result = client.call('DELETE', '/dev/v1/sessions/current')
            client.session_file.unlink(missing_ok=True)
        elif command in ('me', 'fixtures'):
            result = client.call('GET', '/dev/v1/' + command)
        elif command == 'export':
            if not args.output:
                raise ValueError('export requires --output with a new JSON file.')
            records, offset = [], 0
            while offset is not None:
                page = client.call('GET', '/dev/v1/reviews?' + urlencode({'limit': POLICY['history_max_page_size'], 'offset': offset}))
                for row in page['reviews']:
                    records.append(client.call('GET', f"/dev/v1/reviews/{row['id']}/context"))
                offset = page['next_offset']
            result = {'schema_version': POLICY['schema_version'], 'data_kind': 'synthetic_only',
                      'training_label_status': 'unreviewed_synthetic_not_ground_truth', 'reviews': records}
        elif command == 'catalog':
            result = client.call('GET', '/dev/v1/catalog?' + urlencode({'q': args.query, 'category': args.category}))
        elif command == 'history':
            result = client.call('GET', '/dev/v1/reviews?' + urlencode({'limit': args.limit, 'offset': args.offset}))
        elif command in ('start', 'demo'):
            key = args.request_key or uuid.uuid4().hex
            body = {'request_key': key, 'data_kind': 'synthetic_only', 'fixture': args.fixture, 'goal': args.goal}
            if args.app_context:
                context = json.loads(args.app_context.read_text())
                if not isinstance(context, dict) or set(context) != {'weather_region'}:
                    raise ValueError('App context must contain only weather_region; do not export GPS coordinates.')
                body.update(context)
            if args.products:
                body['products'] = json.loads(args.products.read_text())
            print(f'request_key={key}', file=sys.stderr)
            result = client.call('POST', '/dev/v1/reviews', body)
            client.remember(last_review=result['id'])
            if command == 'demo':
                for _ in range(POLICY['demo_max_turns']):
                    if result['response']['status'] != 'awaiting_user':
                        break
                    question = result['response']['questions'][0]
                    ids = {c['id'] for c in question['choices']}
                    field = question['id'].split('|')[-1]
                    choice = {'method.friction': 'strong', 'method.drying': 'rubbing_strongly'}.get(field)
                    if choice not in ids:
                        choice = 'ordinary' if 'ordinary' in ids else 'unknown'
                    if choice not in ids:
                        raise ValueError('Demo has no synthetic answer for this question; use answer explicitly.')
                    result = client.call('POST', f"/dev/v1/reviews/{result['id']}/turns", {
                        'request_key': f"demo:{result['id']}:{result['revision']}", 'expected_revision': result['revision'],
                        'choice_selection': {'turn_index': question['turn_index'], 'question_id': question['id'], 'choice_id': choice}})
                else:
                    raise ValueError('Demo turn limit reached; persisted review can be inspected with show.')
        else:
            review = args.review or client.session.get('last_review')
            if not review or not all(c in '0123456789abcdef' for c in review) or len(review) != 32:
                raise ValueError('Run start/demo first, or pass --review with a valid ID.')
            route = '/dev/v1/reviews/' + review
            result = client.call('GET', route + ('/context' if command == 'context' else ''))
            if command in ('answer', 'stop'):
                response = result['response']
                question = response['questions'][0] if response['questions'] else None
                qid = 'afa.stop' if command == 'stop' else args.question or (question or {}).get('id')
                if not qid:
                    raise ValueError('Review has finished. Use context controls and --question to correct a past answer.')
                key = args.request_key or uuid.uuid4().hex
                print(f'request_key={key}', file=sys.stderr)
                choice = 'stop' if command == 'stop' else args.choice
                if choice == 'stop':
                    qid = 'afa.stop'
                result = client.call('POST', route + '/turns', {
                    'request_key': key, 'expected_revision': args.revision or result['revision'],
                    'choice_selection': {'turn_index': args.revision or response['trace']['turn_index'],
                                         'question_id': qid, 'choice_id': choice}})
        if args.output:
            private_json(args.output, result, overwrite=False)
            print(str(args.output.resolve()))
        else:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (ValueError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
