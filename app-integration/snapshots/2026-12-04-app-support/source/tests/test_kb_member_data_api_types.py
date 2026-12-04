"""Model Data API's int8 binding, rather than psycopg's narrow small integers."""
import json
import re

import pytest
from test_kb_member_population_scope import scoped_case, review, worker, public_member, public_vault
from test_kb_member_completion import body
from skin_engine.kb_preview import member_rounds as rounds
from poppy_postgres17 import postgres17

pytestmark=pytest.mark.usefixtures("postgres17")


def test_int8_wire_revision_runs_scope_questions_and_completion(scoped_case, monkeypatch):
    h, bridge, model, _, payload, start = scoped_case
    original = h.rds.execute_statement
    typed = []
    def execute(**kwargs):
        sql = kwargs['sql']
        for parameter in kwargs.get('parameters', []):
            if 'longValue' in parameter['value']:
                name = parameter['name']
                sql = re.sub(r'(?<!:):' + re.escape(name) + r'\b',
                             'CAST(:' + name + ' AS bigint)', sql)
                typed.append(name)
        return original(**{**kwargs, 'sql': sql})
    monkeypatch.setattr(h.rds, 'execute_statement', execute)
    payload['context']['population'] = 'adult'
    started = start(payload)
    assert started['statusCode'] == 200, (started, h.wire_errors, [type(e).__name__ for e in h.errors])
    turn = body(started)
    assert 'revision' in typed and turn['status'] == 'ready'
    q = turn['display']['questions'][0]
    turn = body(h.work(inspect=lambda w,a:rounds.answer(w,bridge,model,a,
        dict(command='answer',operation_ref=turn['operation_ref'],step=turn['step'],path=q['path'],value='skipped'))))
    saved = body(h.work(inspect=lambda w,a:rounds.finish(w,bridge,a,
        dict(command='finish',operation_ref=turn['operation_ref'],step=turn['step']))))
    assert saved['status'] == 'completed'
    assert h.db.execute("SELECT status FROM service.app_quota_usage").fetchall() == [{'status':'completed'}]


def test_pre_fix_admitted_draft_resumes_same_operation_without_second_start(scoped_case,monkeypatch):
    from test_app_public_member_composition import TOKEN
    from test_app_public_dispatch import event
    from test_app_public_runtime_context import issue
    from skin_engine.kb_preview.member_http import KbMemberCandidateDispatcher,compose_kb_member_routes
    from test_app_public_dispatch import handlers
    from skin_engine.kb_preview import member_completion as completion
    h,bridge,model,_,payload,start=scoped_case
    # Recreate the earlier two-transaction writer: the draft was committed
    # before the failed reservation. New admissions roll both records back.
    from skin_engine.miray_closed_loop_envelope_store_test import _Transaction
    def legacy_append(ctx,binding,plaintext,expiry):
        ctx.append(binding=binding,plaintext=plaintext,existing_expires_at=expiry)
        return None
    monkeypatch.setattr(_Transaction,'seal_review_session',legacy_append)
    original=h.rds.execute_statement
    broken=[True]
    def typed(**kw):
        sql=kw['sql']
        if broken[0] and 'SELECT service.guard_kb_choice_reservation' in sql:
            sql=sql.replace('CAST(:revision AS integer)',':revision')
        for p in kw.get('parameters',[]):
            if 'longValue' in p['value']:
                sql=re.sub(r'(?<!:):'+re.escape(p['name'])+r'\b','CAST(:'+p['name']+' AS bigint)',sql)
        return original(**{**kw,'sql':sql})
    monkeypatch.setattr(h.rds,'execute_statement',typed)
    payload['context']['population']='adult'
    assert start(payload)['statusCode']==503
    assert h.db.execute('SELECT count(*) n FROM service.app_quota_usage').fetchone()['n']==0
    request_review=rounds.review_for_request(payload['request_id'])
    operation=[]
    body(h.work(read=True,inspect=lambda w,a:w._tx(a,lambda d:operation.append(completion.operation_for_review(d.original,request_review)) or {})))
    broken[0]=False
    resumed=body(h.work(inspect=lambda w,a:rounds.recover_start(w,bridge,model,a,operation[0])))
    assert resumed['status']=='ready' and resumed['operation_ref']==operation[0].operation_ref
    assert h.db.execute('SELECT count(*) n FROM service.app_quota_usage').fetchone()['n']==1
