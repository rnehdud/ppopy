"""Public record storage over four distinct limited roles in real local PG."""
from copy import deepcopy
from datetime import datetime,timedelta,timezone
import hashlib
import importlib
import json
from types import SimpleNamespace

import pytest

from test_app_public_member_composition import public_member,call,TOKEN,ROOT
from test_app_public_runtime_context import issue
from test_app_public_dispatch import handlers,event
from test_miray_closed_loop_kms_test import FakeKms
from skin_engine.app_public_data_api import PublicRequestDataApi,_fingerprint
from skin_engine.app_public_dispatch import PublicAuthDispatcher
from skin_engine.app_public_loop_database import PublicLoopRequestDatabase
from skin_engine.app_public_loop_store import PublicLoopEnvelopeRecordStore
from skin_engine.miray_closed_loop_envelope_store_test import LockBoundLoopBearerVerifier,_issue_server_loop_record_binding
from skin_engine.app_account_postgres import PostgresAccountRepository
from skin_engine.app_server_verifiers import PostgresSensitiveConsentVerifier
from skin_engine.config_loader import load
from test_app_apple_token_kms_local import KEY
from tools.p3_a04_migration import split_sql_statements


def ref(value):return 'sha256:'+hashlib.sha256(value.encode()).hexdigest()


def binding(scope='loop_event',name='public-record'):
    c=load('app_public_loop_store_review');d=load(c['binding_kind_config'][scope])
    return _issue_server_loop_record_binding(scope=scope,record_ref=ref(name),
        kind='snapshot' if scope=='loop_event' else d['purpose'],references=(ref('original-operation'),))


@pytest.fixture
def public_vault(public_member,monkeypatch):
    db,app,environment,rds,configs=public_member
    state=call(app,'GET','/api/v1/app/history-consent')
    call(app,'POST','/api/v1/app/history-consent',dict(choice='grant',notice_version=state['notice_version'],revision=state['revision']))
    for name in ('0023_app_routine_result_review.sql','0057_app_loop_envelope_records_review.sql','0029_app_closed_loop_schema_review.sql','0058_app_loop_domain_test_review.sql'):
        for sql in split_sql_statements((ROOT/'db/app'/name).read_text()):db.execute(sql)
    db.execute('CREATE ROLE miray_public_fixture_loop_reserver LOGIN NOINHERIT')
    roles=dict(loop_read='miray_app_loop_envelope_reader',loop_write='miray_app_loop_envelope_writer',loop_reserve='miray_public_fixture_loop_reserver')
    policy=configs['app_public_database_binding_review']
    for purpose,role in roles.items():
        db.execute('ALTER ROLE '+role+' LOGIN')
        db.execute('GRANT USAGE ON SCHEMA service TO '+role)
        db.execute('GRANT EXECUTE ON FUNCTION service.app_withdrawal_database_origin() TO '+role)
        policy['credentials'][purpose]=dict(role=role,secret_arn='arn:aws:secretsmanager:ap-northeast-2:000000000000:secret:synthetic-'+purpose+'-ABC123',operations=['member_read','member_intake'])
    pin=_fingerprint(dict(credentials=policy['credentials'],owner_secret_arn=policy['owner_secret_arn']))
    configs['app_public_runtime_review']['deployment']['credential_policy_sha256']=pin
    environment['APP_PUBLIC_CREDENTIAL_POLICY_SHA256']=pin
    p=deepcopy(load('app_public_loop_crypto_review'));p['key_id']=KEY;configs['app_public_loop_crypto_review']=p
    for name in ('app_public_loop_crypto','app_public_loop_store','miray_closed_loop_envelope_store_test','app_public_loop_domain','miray_closed_loop_domain_test'):
        module=importlib.import_module('skin_engine.'+name);original=module.load
        monkeypatch.setattr(module,'load',lambda name,original=original:configs[name] if name in configs else original(name))
    kms=FakeKms();kms.meta=SimpleNamespace(region_name='ap-northeast-2',endpoint_url='https://kms.ap-northeast-2.amazonaws.com',
        config=SimpleNamespace(retries={'total_max_attempts':1},connect_timeout=3,read_timeout=3,proxies={}))
    execute=rds.execute_statement;wire_errors=[]
    def bounded_response(**kwargs):
        try:result=execute(**kwargs)
        except Exception as exc:
            wire_errors.append(str(exc))
            raise
        if 'formattedRecords' in result:
            raw=result['formattedRecords'];rows=json.loads(raw)
            assert len(raw.encode())<=1024*1024,'fixture Data API result limit'
            assert all(len(json.dumps(row).encode())<=64*1024 for row in rows),'fixture Data API row limit'
        return result
    monkeypatch.setattr(rds,'execute_statement',bounded_response)
    leases=[];contexts=[];disposed=[];errors=[]
    def run(work,*,mode='write',token=TOKEN,domain=False,worker=False,transaction_scoped=False):
        context=issue(environment)
        def handle(value,operation):
            ports={name:PublicRequestDataApi(rds,operation=operation,purpose=purpose) for name,purpose in
                dict(auth='account',reader='loop_read',writer='loop_write',reserver='loop_reserve').items()}
            lease=PublicLoopRequestDatabase(operation=operation,**ports,dispose=lambda:disposed.append(True));leases.append(lease)
            verifier=LockBoundLoopBearerVerifier(lease.verify_execute)
            try:
                participant=verifier.verify_for_member_login(token)
                accounts=PostgresAccountRepository(lease.verify_execute,lease.reserve_begin,lease.commit,lease.rollback)
                sensitive=PostgresSensitiveConsentVerifier(accounts).verify(participant)
                def authority():
                    fresh=verifier.verify_for_member_login(token)
                    if fresh.participant_id!=participant.participant_id:raise PermissionError('same original participant required')
                    return True
                store=PublicLoopEnvelopeRecordStore(database=lease,client_factory=lambda name:kms,locked_session_verifier=verifier,
                    request_authority=authority if worker else None,
                    transaction_authority=authority if transaction_scoped else None)
                def perform(ctx):contexts.append(ctx);return work(ctx,lease)
                if domain:
                    from skin_engine.app_public_loop_domain import PublicDomainLoopStore
                    store=PublicDomainLoopStore(store)
                if worker:
                    result=work(store,lease,dict(participant=participant,sensitive_consent=sensitive))
                else:
                    result=store.transaction(participant=participant,sensitive_consent=sensitive,work=perform)
                return dict(statusCode=200,body=json.dumps(result))
            except Exception as exc:
                errors.append(exc)
                raise
            finally:lease.close()
        path='/api/v1/app/loop/state' if mode=='read' else '/api/v1/app/loop/state/registration'
        return PublicAuthDispatcher(context=context,routes=handlers(handle)).dispatch(event('GET' if mode=='read' else 'POST',path))
    return SimpleNamespace(db=db,rds=rds,kms=kms,environment=environment,configs=configs,run=run,leases=leases,contexts=contexts,disposed=disposed,errors=errors,wire_errors=wire_errors)


@pytest.mark.parametrize('scope',list(load('app_public_loop_store_review')['binding_kind_config']))
def test_restricted_public_roles_roundtrip_every_scope_with_original_deadline(public_vault,scope):
    h=public_vault;b=binding(scope);payload=b'synthetic protected service history';deadline=datetime.now(timezone.utc)+timedelta(hours=2)
    result=h.run(lambda ctx,_:ctx.append(binding=b,plaintext=payload,existing_expires_at=deadline))
    assert result['statusCode']==200,result
    seen=[]
    result=h.run(lambda ctx,_:(seen.append(ctx.read(binding=b)) or {'read':True}),mode='read')
    assert result['statusCode']==200,result
    assert seen==[payload] and len(h.kms.calls)==2 and h.disposed==[True,True]
    row=h.db.execute('SELECT payload_ciphertext,encryption_key_ref,delete_after FROM care_sensitive.app_history_record WHERE record_ref=%s',(b.record_ref,)).fetchone()
    assert bytes(row['payload_ciphertext']).startswith(b'PLK1') and bytes(row['payload_ciphertext'])!=payload
    assert row['encryption_key_ref']=='poppy-public-loop-envelope-v1:'+KEY and row['delete_after']==deadline
    # Neither reader nor writer is the auth principal; no role is inherited.
    sql_roles={kw['secretArn'] for name,kw in h.rds.calls if name=='begin'}
    assert any('loop_write' in name for name in sql_roles) and any('loop_read' in name for name in sql_roles)
    assert not any('loop_reserve' in name for name in sql_roles)
    with pytest.raises(PermissionError):h.contexts[-1].live()


def test_new_read_request_rechecks_withdrawal_before_unwrap(public_vault):
    h=public_vault;b=binding()
    assert h.run(lambda ctx,_:ctx.append(binding=b,plaintext=b'synthetic data'))['statusCode']==200
    h.db.execute("UPDATE service.app_history_consent SET status='ENDED',ended_at=now(),end_reason='sensitive_consent_withdrawal'")
    n=len(h.kms.calls)
    assert h.run(lambda ctx,_:ctx.read(binding=b),mode='read')['statusCode']==503
    assert len(h.kms.calls)==n


def test_read_request_cannot_reserve_or_write(public_vault):
    h=public_vault
    def work(ctx,lease):
        with pytest.raises(PermissionError):lease.reserve_begin()
        with pytest.raises(PermissionError):ctx.append(binding=binding(),plaintext=b'synthetic data')
        return {'denied':True}
    assert h.run(work,mode='read')['statusCode']==200
    assert h.kms.calls==[]


def test_unknown_commit_stops_all_roles_including_auth_cleanup(public_vault,monkeypatch):
    h=public_vault;original=h.rds.commit_transaction
    def lost(**kwargs):original(**kwargs);raise TimeoutError('synthetic unknown loop COMMIT')
    monkeypatch.setattr(h.rds,'commit_transaction',lost)
    result=h.run(lambda ctx,_:ctx.append(binding=binding(),plaintext=b'synthetic data'))
    assert result['statusCode']==503
    assert h.rds.calls[-1][0]=='commit' and h.leases[-1]._uncertain is True and h.disposed==[True]
    assert h.db.execute('SELECT count(*) AS n FROM care_sensitive.app_loop_envelope_record').fetchone()['n']==1


def test_late_pause_after_kms_rolls_back_record_transaction_without_key_retry(public_vault):
    h=public_vault;h.kms.after=lambda _:h.environment.update(APP_MEMBER_INTAKE_PAUSED='true')
    result=h.run(lambda ctx,_:ctx.append(binding=binding(),plaintext=b'synthetic data'))
    assert result['statusCode']==503 and len(h.kms.calls)==1
    assert h.db.execute('SELECT count(*) AS n FROM care_sensitive.app_loop_envelope_record').fetchone()['n']==0
    assert h.disposed==[True]


def test_maximum_result_ciphertext_is_read_in_bounded_rows_and_batches(public_vault):
    h=public_vault;b=binding('admission','large-intake')
    maximum=load('miray_closed_loop_admission')['max_plaintext_bytes']
    payload=b'x'*maximum
    assert h.run(lambda ctx,_:ctx.append(binding=b,plaintext=payload))['statusCode']==200
    h.rds.calls.clear();seen=[]
    result=h.run(lambda ctx,_:(seen.append(ctx.read(binding=b)) or {'read':True}),mode='read')
    assert result['statusCode']==200,result
    assert seen==[payload]
    batches=[kw for name,kw in h.rds.calls if name=='execute' and 'generate_series' in kw.get('sql','')]
    assert len(batches)>1 and all('payload_ciphertext' in row['sql'] for row in batches)
    assert len(h.kms.calls)==2


def test_incomplete_or_reordered_chunk_reply_never_reaches_unwrap(public_vault,monkeypatch):
    h=public_vault;b=binding()
    assert h.run(lambda ctx,_:ctx.append(binding=b,plaintext=b'x'*20000))['statusCode']==200
    original=h.rds.execute_statement
    def reordered(**kwargs):
        result=original(**kwargs)
        if 'generate_series' in kwargs['sql']:
            rows=json.loads(result['formattedRecords']);rows[0]['chunk_offset']+=1
            return {**result,'formattedRecords':json.dumps(rows)}
        return result
    monkeypatch.setattr(h.rds,'execute_statement',reordered)
    assert h.run(lambda ctx,_:ctx.read(binding=b),mode='read')['statusCode']==503
    assert len(h.kms.calls)==1


def test_reader_cannot_reclassify_existing_server_binding(public_vault):
    h=public_vault;b=binding()
    assert h.run(lambda ctx,_:ctx.append(binding=b,plaintext=b'synthetic retained history'))['statusCode']==200
    other=_issue_server_loop_record_binding(scope='loop_event',record_ref=b.record_ref,kind='snapshot',references=(ref('foreign-operation'),))
    assert h.run(lambda ctx,_:ctx.read(binding=other),mode='read')['statusCode']==503
    assert len(h.kms.calls)==1


def test_public_domain_reopens_original_chain_without_treating_acceptance_as_actual_use(public_vault):
    from test_miray_closed_loop import snapshot,decision,actual
    h=public_vault
    assert h.run(lambda ctx,_:ctx.append(event_ref=ref('s0'),kind='snapshot',payload=snapshot()),domain=True)['statusCode']==200
    assert h.run(lambda ctx,_:ctx.append(event_ref=ref('d0'),kind='decision',payload=decision()),domain=True)['statusCode']==200
    accepted=dict(decision_ref=ref('d0'),recommendation_id=ref('recommendation'),response='accepted')
    assert h.run(lambda ctx,_:ctx.append(event_ref=ref('accepted'),kind='recommendation_response',payload=accepted),domain=True)['statusCode']==200
    episodes=[]
    result=h.run(lambda ctx,_:(episodes.append(ctx.episode(ref('d0'))) or {'read':True}),mode='read',domain=True)
    assert result['statusCode']==200,result
    assert episodes[0]['actual_actions']==[] and episodes[0]['outcome'] is None
    assert h.db.execute('SELECT count(*) AS n FROM care_sensitive.app_closed_loop_event').fetchone()['n']==3
    action=actual();action['effective_from']=datetime.now(timezone.utc).isoformat()
    assert h.run(lambda ctx,_:ctx.append(event_ref=ref('a0'),kind='actual_action',payload=action),domain=True)['statusCode']==200
    next_state=snapshot(datetime.now(timezone.utc),'4')
    assert h.run(lambda ctx,_:ctx.append(event_ref=ref('s1'),kind='snapshot',payload=next_state),domain=True)['statusCode']==200
    followup=dict(decision_ref=ref('d0'),actual_action_refs=[ref('a0')],next_snapshot_ref=ref('s1'),other_changes='none_reported')
    assert h.run(lambda ctx,_:ctx.append(event_ref=ref('f0'),kind='followup',payload=followup),domain=True)['statusCode']==200
    assert h.run(lambda ctx,_:(episodes.append(ctx.episode(ref('d0'))) or {'read':True}),mode='read',domain=True)['statusCode']==200
    assert episodes[-1]['outcome']['automatic_improvement_judgment'] is False
    assert episodes[-1]['outcome']['attribution_confidence']=='not_assessed'
    assert episodes[-1]['outcome']['actual_action_refs']==[ref('a0')]
    assert all(bytes(r['payload_ciphertext']).startswith(b'PLK1') for r in h.db.execute('SELECT payload_ciphertext FROM care_sensitive.app_history_record').fetchall())


def test_known_precommit_pause_rolls_back_original_transaction_once(public_vault,monkeypatch):
    h=public_vault;b=binding()
    def work(ctx,lease):
        writer=lease._adapters['writer'];commit=writer.commit
        def pause(tx):
            h.environment['APP_MEMBER_INTAKE_PAUSED']='true'
            return commit(tx)
        monkeypatch.setattr(writer,'commit',pause)
        return ctx.append(binding=b,plaintext=b'synthetic retained history')
    assert h.run(work)['statusCode']==503
    assert h.db.execute('SELECT count(*) AS n FROM care_sensitive.app_loop_envelope_record').fetchone()['n']==0
    writer_rollbacks=[kw for name,kw in h.rds.calls if name=='rollback' and 'loop_write' in kw['secretArn']]
    writer_commits=[kw for name,kw in h.rds.calls if name=='commit' and 'loop_write' in kw['secretArn']]
    assert len(writer_rollbacks)==1 and writer_commits==[]
    assert h.leases[-1]._uncertain is False


def test_pause_after_commit_ack_withholds_delivery_without_claiming_rollback(public_vault,monkeypatch):
    h=public_vault;b=binding();commit=h.rds.commit_transaction
    def pause(**kwargs):
        result=commit(**kwargs)
        if 'loop_write' in kwargs['secretArn']:h.environment['APP_MEMBER_INTAKE_PAUSED']='true'
        return result
    monkeypatch.setattr(h.rds,'commit_transaction',pause)
    assert h.run(lambda ctx,_:ctx.append(binding=b,plaintext=b'synthetic retained history'))['statusCode']==503
    assert h.db.execute('SELECT count(*) AS n FROM care_sensitive.app_loop_envelope_record').fetchone()['n']==1
    writer_rollbacks=[kw for name,kw in h.rds.calls if name=='rollback' and 'loop_write' in kw['secretArn']]
    assert writer_rollbacks==[] and h.leases[-1]._uncertain is False
