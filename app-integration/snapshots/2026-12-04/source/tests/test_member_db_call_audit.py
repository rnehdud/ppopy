"""Numeric SQL-call audit on disposable PG17, never a live member payload dump."""
from collections import Counter
from pathlib import Path
from uuid import uuid4
import hashlib
import inspect
import json
import os
import re
import pytest
from test_kb_atomic_code_policy import local_endpoint, scoped_case, postgres17
from test_kb_member_population_scope import review, worker, public_vault, public_member
from test_kb_member_completion import body
from skin_engine.app_public_data_api import _PROBE
from skin_engine.miray_closed_loop_envelope_store_test import (
    LIVE_RECORD_AUTHORITY_SQL, record_read_snapshot_sql, record_append_snapshot_sql)


def category(sql):
    if sql == _PROBE: return 'origin_role_probe'
    if record_append_snapshot_sql() in sql: return 'encrypted_record_insert_pair'
    if record_read_snapshot_sql() in sql: return 'record_read_with_authority'
    if 'complete_kb_choice_result(' in sql: return 'completion_write_function'
    if re.search(r'\b(INSERT INTO|DELETE FROM)\b|(?<!FOR )\bUPDATE\s+[a-z_]+\.', sql): return 'other_mutation'
    if LIVE_RECORD_AUTHORITY_SQL in sql: return 'live_authority_and_touched_records'
    if 'participant_session' in sql: return 'session_and_account'
    if sql.startswith('SET ') or 'set_config(' in sql: return 'transaction_setup'
    return 'other_repository_read_or_lock'


@pytest.mark.usefixtures('postgres17')
def test_operation_call_audit(local_endpoint, monkeypatch):
    from skin_engine.kb_preview import member_rounds, member_afa
    monkeypatch.setattr(member_rounds, '_new_afa_version', lambda ctx: member_afa.ADAPTIVE_VERSION)
    h, _, p, request = local_endpoint
    p.update(command='start_afa',context={'goal':'review','discomfort':'none','concern':'none','population':'adult'})
    execute = h.rds.execute_statement; trace=[]; reports=[]
    def traced(**kwargs):
        sql=kwargs['sql']
        stack=[f.function for f in inspect.stack() if '/skin_engine/' in f.filename]
        trace.append(dict(category=category(sql), sql_sha256=hashlib.sha256(sql.encode()).hexdigest(),
                          callers=stack[-10:]))
        return execute(**kwargs)
    monkeypatch.setattr(h.rds,'execute_statement',traced)
    def run(name, channel, payload):
        offset=len(h.rds.calls); begin=len(trace); kms=len(h.kms.calls)
        result=body(request(channel,payload)); calls=h.rds.calls[offset:]; sql=trace[begin:]
        methods=Counter(method for method,_ in calls)
        groups=Counter(row['category'] for row in sql)
        assert sum(groups.values())==methods['execute']
        reports.append(dict(name=name,total=len(calls),methods=dict(methods),sql_categories=dict(groups),
            kms=len(h.kms.calls)-kms,templates=[dict(sql_sha256=key,count=n,
                category=next(r['category'] for r in sql if r['sql_sha256']==key))
                for key,n in Counter(row['sql_sha256'] for row in sql).most_common()],
            caller_counts=dict(Counter(' > '.join(r['callers']) for r in sql))))
        return result
    turn=run('start','intake',p);op=turn['operation_ref']
    run('resume','read',dict(command='session',operation_ref=op))
    q=turn['display']['questions'][0]
    turn=run('answer','intake',dict(command='answer',operation_ref=op,step=turn['step'],path=q['path'],value='unknown'))
    run('save','intake',dict(command='finish',operation_ref=op,step=turn['step']))
    run('list','read',dict(command='list_summaries'))
    run('read','read',dict(command='read',operation_ref=op))
    run('start_with_previous_context','intake',{**p,'request_id':str(uuid4())})
    target=Path(os.environ.get('MEMBER_DB_AUDIT','build/db-catalog-audit-20261201/call-audit.json'))
    target.parent.mkdir(parents=True,exist_ok=True)
    target.write_text(json.dumps(dict(synthetic=True,live_latency=False,requests=reports),indent=2)+'\n')
