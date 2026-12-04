"""Same disposable PG17 workflow before/after; never runs against member data."""
from collections import Counter
from pathlib import Path
from uuid import uuid4
import json
import os
import time
import pytest
from test_kb_atomic_code_policy import local_endpoint, scoped_case, postgres17
from test_kb_member_population_scope import review, worker, public_vault, public_member
from test_kb_member_completion import body


@pytest.mark.usefixtures('postgres17')
def test_workflow_profile(local_endpoint, monkeypatch):
    from skin_engine.kb_preview import member_rounds, member_afa
    from skin_engine.app_public_loop_crypto import PublicLoopEnvelopeCipher
    h, _, p, request = local_endpoint
    monkeypatch.setattr(member_rounds, '_new_afa_version', lambda ctx: member_afa.ADAPTIVE_VERSION)
    p.update(command='start_afa', context=dict(goal='review', discomfort='none', concern='none', population='adult'))
    latency_ms = float(os.environ.get('MEMBER_DB_RTT_MS', '0'))
    decrypted = []
    decrypt = PublicLoopEnvelopeCipher.decrypt
    def counted(self, *a, **kw):
        value = decrypt(self, *a, **kw)
        decrypted.append(len(value))
        return value
    monkeypatch.setattr(PublicLoopEnvelopeCipher, 'decrypt', counted)
    for method in ('execute_statement', 'begin_transaction', 'commit_transaction', 'rollback_transaction'):
        original = getattr(h.rds, method)
        def delayed(_original=original, **kw):
            if latency_ms: time.sleep(latency_ms / 1000)
            return _original(**kw)
        monkeypatch.setattr(h.rds, method, delayed)
    reports = []
    def run(name, channel, payload):
        offset, kms, dec = len(h.rds.calls), len(h.kms.calls), len(decrypted)
        started = time.perf_counter()
        result = body(request(channel, payload))
        reports.append(dict(name=name, elapsed_ms=round(1000*(time.perf_counter()-started), 2),
            db_calls=len(h.rds.calls)-offset, methods=dict(Counter(m for m, _ in h.rds.calls[offset:])),
            kms_calls=len(h.kms.calls)-kms, decrypted_records=len(decrypted)-dec,
            decrypted_bytes=sum(decrypted[dec:])))
        return result
    for i in range(3):
        turn = run('start', 'intake', {**p, 'request_id':str(uuid4())})
        op = turn['operation_ref']
        assert run('resume', 'read', dict(command='session', operation_ref=op)) == turn
        q = turn['display']['questions'][0] if turn['display']['questions'] else turn['answer_controls'][0]
        turn = run('answer', 'intake', dict(command='answer', operation_ref=op, step=turn['step'], path=q['path'], value='unknown'))
        if turn['display']['questions']:
            turn = body(request('intake', dict(command='answer', operation_ref=op, step=turn['step'], path='afa.stop', value='stop')))
        saved = run('save', 'intake', dict(command='finish', operation_ref=op, step=turn['step']))
        assert saved['result'] == turn['display']
        assert run('read', 'read', dict(command='read', operation_ref=op)) == saved
        for _ in range(3):
            page = run('list_'+str(i+1), 'read', dict(command='list_summaries'))
            assert len(page['records']) == i+1
            assert all('summary' in row for row in page['records'])
    target = Path(os.environ['MEMBER_DB_PROFILE'])
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(dict(synthetic=True, actual_aws=False, injected_db_rtt_ms=latency_ms,
        requests=reports), indent=2)+'\n')
