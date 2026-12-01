"""Actual local HTTP AFA/RAG/model/persistence check with synthetic accounts only."""
import argparse
import hashlib
import json
from pathlib import Path
import secrets
import time
from urllib.request import Request, build_opener, ProxyHandler

from tools.slm_dev import Client, private_json
from tools.qwen35_experiment import ROOT, write


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase', choices=['run', 'reopen'])
    parser.add_argument('--name', required=True)
    parser.add_argument('--key-file', type=Path, required=True)
    parser.add_argument('--port', type=int, default=4190)
    parser.add_argument('--model-port', type=int, default=4192)
    args = parser.parse_args()
    if Path(args.name).name != args.name:
        parser.error('Single run name required')
    dest = ROOT / 'outputs/qwen35' / args.name
    dest.mkdir(parents=True, exist_ok=True)
    client = Client(f'http://127.0.0.1:{args.port}', dest / 'session.json')
    key = args.key_file.read_text().strip()

    def health():
        req = Request(f'http://127.0.0.1:{args.model_port}/health', headers={'Authorization': 'Bearer ' + key})
        with build_opener(ProxyHandler({})).open(req, timeout=5) as response:
            return json.load(response)

    if args.phase == 'reopen':
        original = json.loads((dest / 'run.json').read_text())
        before = health()
        results = []
        for row in original['reviews']:
            start = time.monotonic()
            current = client.call('GET', f"/dev/v1/reviews/{row['review_id']}/context")
            results.append({'review_id': row['review_id'], 'identical': digest(current) == row['context_sha256'],
                            'seconds': time.monotonic() - start})
        after = health()
        write(dest / 'reopen.json', {'rows': results,
            'additional_model_calls': after['actual_generations'] - before['actual_generations'],
            'service_restart_is_verified_separately': True})
        print(json.dumps({'reopened': len(results), 'identical': all(r['identical'] for r in results),
                          'additional_calls': after['actual_generations'] - before['actual_generations']}))
        return

    credentials = {'username': 'dev-qwen-' + secrets.token_hex(4), 'password': secrets.token_urlsafe(24)}
    private_json(dest / 'credentials.json', credentials, overwrite=False)
    client.call('POST', '/dev/v1/users', credentials, authenticated=False)
    session = client.call('POST', '/dev/v1/sessions', credentials, authenticated=False)
    client.remember(token=session['token'])
    before = health()
    results = []
    fixtures = ['default', 'virtual_user_01_cleansing_sun', 'virtual_user_02_moisturizing_dry',
                'virtual_user_03_recent_breakout_hold']
    for fixture in fixtures:
        calls_before = health()['actual_generations']
        start = time.monotonic()
        record = client.call('POST', '/dev/v1/reviews', {'request_key': fixture + '-start',
            'data_kind': 'synthetic_only', 'fixture': fixture, 'goal': 'review'})
        turns = []
        last_payload = None
        for i in range(100):
            if record['response']['status'] != 'awaiting_user':
                break
            q = record['response']['questions'][0]
            choices = {c['id'] for c in q['choices']}
            answer = {'method.friction': 'strong', 'method.drying': 'rubbing_strongly'}.get(q['id'].split('|')[-1])
            if answer not in choices:
                answer = 'ordinary' if 'ordinary' in choices else 'unknown'
            if answer not in choices:
                raise ValueError('No explicit synthetic answer')
            last_payload = {'request_key': f"{record['id']}-{record['revision']}",
                'expected_revision': record['revision'], 'choice_selection': {'turn_index': q['turn_index'],
                'question_id': q['id'], 'choice_id': answer}}
            t = time.monotonic()
            record = client.call('POST', f"/dev/v1/reviews/{record['id']}/turns", last_payload)
            turns.append({'question': q['id'], 'seconds': time.monotonic() - t,
                          'status': record['response']['status']})
        else:
            raise ValueError('Synthetic review did not finish')
        model_after = health()
        calls_after = model_after['actual_generations']
        context = client.call('GET', f"/dev/v1/reviews/{record['id']}/context")
        write(dest / (fixture + '.json'), context)
        if last_payload:
            repeated = client.call('POST', f"/dev/v1/reviews/{record['id']}/turns", last_payload)
            assert repeated == record
        assert health()['actual_generations'] == calls_after
        results.append({'fixture': fixture, 'review_id': record['id'], 'turns': turns,
            'seconds': time.monotonic() - start, 'actual_model_calls': calls_after - calls_before,
            'model_generation': model_after.get('last_generation') if calls_after > calls_before else None,
            'fallback': record['response']['trace']['slm_fallback_used'],
            'guardrail_flags': record['response']['trace']['guardrail_flags'],
            'context_sha256': digest(context), 'read_and_retry_additional_model_calls': 0})
        print(fixture, json.dumps({k: results[-1][k] for k in ['actual_model_calls', 'fallback', 'guardrail_flags']}), flush=True)
    write(dest / 'run.json', {'reviews': results, 'model_before': before, 'model_after': health(),
        'scope': 'actual local model + team AFA/RAG/SQLite; not Lambda or real member data',
        'data_kind': 'synthetic_only'})


if __name__ == '__main__':
    main()
