"""Full original public member lookup over real PG + synthetic provider/secret."""
from copy import deepcopy
from datetime import datetime,timezone,timedelta
import hashlib,json,re
from types import SimpleNamespace
import pytest
from test_app_public_auth_composition import composed,worker,public_vault,public_member,apple_tokens,google_tokens
from test_app_public_runtime_context import issue
from test_app_public_product_protocol import payload
from skin_engine.app_public_auth_composition import compose_public_auth_routes
from skin_engine.app_public_data_api import _fingerprint
from skin_engine.app_public_dispatch import PublicAuthDispatcher
from skin_engine.app_public_product_lookup import compose_public_product_lookup_route
from skin_engine.app_public_product_provider import PublicProductProvider
from skin_engine.app_public_product_budget import protocol_sha256
from skin_engine.config_loader import load
from tools.app_public_request_acl_review import statements
from tools.app_public_product_budget_review import prepare
from tools.p3_a04_migration import split_sql_statements
from pathlib import Path

PATH='/api/v1/app/products/web-candidates'

@pytest.fixture
def lookup(composed,monkeypatch):
    h=composed;h.login_provider('google')
    for sql in statements():h.db.execute(sql)
    for sql in split_sql_statements(Path('db/app/0098_app_public_product_budget_review.sql').read_text()):h.db.execute(sql)
    for sql in split_sql_statements(Path('db/app/0099_app_public_product_member_quota_review.sql').read_text()):h.db.execute(sql)
    for sql in split_sql_statements(Path('db/app/0100_app_public_product_transfer_review.sql').read_text()):h.db.execute(sql)
    h.db.execute('ALTER ROLE miray_public_account_service LOGIN')
    credentials=h.configs['app_public_database_binding_review'];credentials['credentials']['account']['role']='miray_public_account_service'
    pin=_fingerprint(dict(credentials=credentials['credentials'],owner_secret_arn=credentials['owner_secret_arn']))
    h.configs['app_public_runtime_review']['deployment']['credential_policy_sha256']=pin;h.environment['APP_PUBLIC_CREDENTIAL_POLICY_SHA256']=pin
    # Exercise live-clock admission against a test-only review window.
    import skin_engine.app_public_product_protocol as protocol
    now = datetime.now(timezone.utc)
    synthetic = {**load('app_public_product_protocol_review'),
                 'reviewed_at': (now-timedelta(days=1)).isoformat(),
                 'pricing_expires_at': (now+timedelta(days=2)).isoformat(),
                 'model_not_after': (now+timedelta(days=2)).isoformat()}
    monkeypatch.setattr(protocol, 'load', lambda name: synthetic if name=='app_public_product_protocol_review' else load(name))
    plan = prepare(budget_ref='public-synthetic-route', budget_micro_usd=1000000, maximum_attempts=10,
                   minimum_interval_seconds=1, expires_at=now+timedelta(days=1), now=now)
    h.db.execute(re.sub(r'(?<!:):([a-z_][a-z0-9_]*)',r'%(\1)s',plan['seed_sql']),plan['seed_parameters'])
    h.db.execute('UPDATE app_public_product_control.budget SET disabled=false')
    p=deepcopy(load('app_public_product_lookup_review'));ref=dict(name=p['secret_name'],arn='arn:aws:secretsmanager:ap-northeast-2:000000000000:secret:'+p['secret_name']+'-Abc123',version_id='c'*32)
    p['binding']=dict(budget_ref=plan['seed_parameters']['budget_ref'],budget_approval_receipt_sha256='d'*64,protocol_sha256=protocol_sha256(now=now),secret=ref)
    import skin_engine.app_public_product_provider as provider_module
    import skin_engine.app_public_product_lookup as lookup_module
    for module in (provider_module,lookup_module):
        original=module.load;monkeypatch.setattr(module,'load',lambda name,original=original:p if name=='app_public_product_lookup_review' else original(name))
    previous_execute=h.rds.execute_statement
    def typed_budget_scalar(**kw):
        if 'app_public_product_control.' not in kw['sql']:return previous_execute(**kw)
        # Existing fixture omitted typed records for SELECT format NONE.
        # Execute once, matching the actual Data API scalar representation.
        h.rds.calls.append(('execute',kw));conn=h.rds.transactions[kw['transactionId']]
        sql=re.sub(r'(?<!:):([a-z_][a-z0-9_]*)',r'%(\1)s',kw['sql'])
        params={r['name']:None if r['value'].get('isNull') else next(iter(r['value'].values())) for r in kw.get('parameters',[])}
        rows=conn.execute(sql,params).fetchall()
        return h.rds.response(records=[[{'stringValue':next(iter(row.values()))}] for row in rows])
    monkeypatch.setattr(h.rds,'execute_statement',typed_budget_scalar)
    h.product_policy=p;h.product_http=[];h.product_secret=[];h.product_failure=False;h.product_after_secret=None;h.product_after_http=None
    class Secrets:
        meta=SimpleNamespace(region_name='ap-northeast-2',endpoint_url='https://secretsmanager.ap-northeast-2.amazonaws.com',service_model=SimpleNamespace(service_name='secretsmanager'),config=SimpleNamespace(retries={'total_max_attempts':1},connect_timeout=3,read_timeout=3,proxies={}))
        def get_secret_value(self,**kw):
            h.product_secret.append(kw)
            if h.product_after_secret:h.product_after_secret()
            return dict(ARN=ref['arn'],Name=ref['name'],VersionId=ref['version_id'],VersionStages=['AWSCURRENT'],ResponseMetadata=dict(HTTPStatusCode=200),SecretString=json.dumps(dict(version='1.0.0',environment='production',purpose='public_app_product_search',api_key='sk-synthetic-route-private-key')))
    class Connection:
        def __init__(self,*args,**kwargs):self.sock=SimpleNamespace(settimeout=lambda n:None)
        def connect(self):pass
        def request(self,*args,**kwargs):h.product_http.append((args,kwargs))
        def getresponse(self):
            if h.product_failure:raise TimeoutError()
            if h.product_after_http:h.product_after_http()
            raw=json.dumps(h.product_payload if hasattr(h,'product_payload') else payload()).encode();chunks=[raw]
            return SimpleNamespace(status=200,getheaders=lambda:[('Content-Type','application/json'),('Content-Length',str(len(raw)))],read=lambda n:chunks.pop(0) if chunks else b'')
        def close(self):pass
    context=issue(h.environment)
    catalog,manifest,digest=h.engine_review
    routes=compose_public_auth_routes(context=context,client_factory=h.fixture_client,after_commit_wakeup=lambda op:None,catalog=catalog,manifest=manifest,expected_manifest_digest=digest)
    routes.update(compose_public_product_lookup_route(context=context,client_factory=lambda service:h.rds if service=='rds-data' else Secrets(),provider_factory=lambda **kw:PublicProductProvider(**kw,connection_factory=Connection)))
    h.app=PublicAuthDispatcher(context=context,routes=routes)
    h.product_start=len(h.rds.calls)
    return h


def call(h,query='브랜드 크림 50ml',token=None,request_id=None,consent=True):
    from uuid import uuid4
    event=dict(rawPath=PATH,rawQueryString='',requestContext=dict(http=dict(method='POST')),headers={'Authorization':'Bearer '+(token or h.token)},isBase64Encoded=False,body=json.dumps(dict(version=h.product_policy['version'],query=query,request_id=request_id or str(uuid4()),transfer_consent=({'version':load('app_public_product_transfer_review')['version'],'accepted':True} if consent is True else consent))))
    return h.app.dispatch(event)

def row(h):return h.db.execute('SELECT * FROM app_public_product_control.budget').fetchone()

def test_original_full_member_route_real_budget_and_no_payload_in_database(lookup,tmp_path):
    h=lookup;reply=call(h);assert reply['statusCode']==200,reply
    result=json.loads(reply['body']);assert result['version']==h.product_policy['version'] and result['candidates'][0]['requires_user_confirmation'] is True and result['auto_confirmed'] is False
    assert len(h.product_http)==len(h.product_secret)==1 and row(h)['debit_micro_usd']==13680 and row(h)['in_flight'] is None
    body=json.loads(h.product_http[0][1]['body']);assert json.loads(body['input'])=={'product_query':'브랜드 크림 50ml'}
    assert h.token not in str(body) and 'account_ref' not in str(body)
    assert all('브랜드 크림 50ml' not in str(kwargs.get('parameters')) for kind,kwargs in h.rds.calls[h.product_start:])
    (tmp_path/'public-product-wire.json').write_text(json.dumps(dict(kind='SYNTHETIC_PUBLIC_MEMBER_PRODUCT_WIRE_NOT_LIVE',query='브랜드 크림 50ml',response=result),ensure_ascii=False,indent=2)+'\n')
    assert not h.db.execute("SELECT has_table_privilege('miray_public_account_service','app_public_product_control.budget','SELECT') AS ok").fetchone()['ok']

@pytest.mark.parametrize('query',['a','12345','person@example.com','제품\n이름','010-1234-5678','x'*201])
def test_bad_input_no_database_or_provider(lookup,query):
    h=lookup;before=len(h.rds.calls);assert call(h,query)['statusCode']==422
    assert len(h.rds.calls)==before and not h.product_http and not h.product_secret and row(h)['attempt_count']==0


def test_invalid_member_before_budget_or_secret(lookup):
    h=lookup;assert call(h,token='n'*43)['statusCode']==401
    assert not h.product_http and not h.product_secret and row(h)['attempt_count']==0


def expire(h):h.db.execute("UPDATE service.participant_session SET created_at=now()-interval '2 seconds',expires_at=now()-interval '1 second' WHERE token_digest=%s",(hashlib.sha256(h.token.encode()).digest(),))


def test_original_member_lost_before_http_refunds_known_unused_budget(lookup):
    h=lookup;h.product_after_secret=lambda:expire(h)
    assert call(h)['statusCode']==401
    assert len(h.product_secret)==1 and not h.product_http and row(h)['debit_micro_usd']==0 and row(h)['in_flight'] is None


def test_member_lost_after_http_settles_without_returning_candidates(lookup):
    h=lookup;h.product_after_http=lambda:expire(h)
    assert call(h)['statusCode']==401
    assert len(h.product_http)==1 and row(h)['debit_micro_usd']==13680


def test_unknown_http_preserves_whole_reservation_and_next_request_never_repeats_provider(lookup):
    h=lookup;h.product_failure=True
    assert call(h)['statusCode']==503
    assert row(h)['debit_micro_usd']==434151 and row(h)['in_flight'] is not None
    assert call(h)['statusCode']==429
    assert len(h.product_http)==len(h.product_secret)==1 and row(h)['attempt_count']==1


def test_expired_price_returns_unavailable_before_any_db_or_secret(lookup):
    h=lookup
    from skin_engine.app_public_product_protocol import _rules
    reviewed = _rules(datetime.now(timezone.utc))
    expiry = datetime.fromisoformat(reviewed['pricing_expires_at'])
    handler=compose_public_product_lookup_route(context=h.app._context,client_factory=lambda _:pytest.fail('SDK touched'),clock=lambda:expiry)[('POST',PATH)]
    h.app._routes[('POST',PATH)]=handler
    before=len(h.rds.calls);reply=call(h)
    assert reply['statusCode']==503 and json.loads(reply['body'])['code']=='external_product_search_unavailable'
    assert len(h.rds.calls)==before and not h.product_http and not h.product_secret


def test_unprepared_public_binding_stays_closed_without_creating_clients(composed):
    h=composed;before=len(h.rds.calls);clients=len(h.clients)
    event=dict(rawPath=PATH,rawQueryString='',requestContext=dict(http=dict(method='POST')),headers={'Authorization':'Bearer '+h.token},isBase64Encoded=False,body=json.dumps(dict(version=load('app_public_product_lookup_review')['version'],query='브랜드 크림',request_id='12345678-1234-4234-8234-123456789012',transfer_consent={'version':load('app_public_product_transfer_review')['version'],'accepted':True})))
    result=h.app.dispatch(event)
    assert result['statusCode']==503 and len(h.rds.calls)==before and len(h.clients)==clients


# Launch blocker: this acceptance test must pass before public activation.
def test_successful_public_product_lookup_settles_original_member_quota(lookup):
    h=lookup;reply=call(h);assert reply['statusCode']==200
    usage=h.db.execute("SELECT feature,status FROM service.app_quota_usage WHERE feature='ai_product_lookup'").fetchall()
    assert usage==[dict(feature='ai_product_lookup',status='completed')]


def member_usage(h):
    return h.db.execute("SELECT status FROM service.app_quota_usage WHERE feature='ai_product_lookup'").fetchall()


def test_same_delivery_never_debits_or_dispatches_twice_even_with_changed_query(lookup):
    h=lookup;delivery='12345678-1234-4234-8234-123456789012'
    assert call(h,request_id=delivery)['statusCode']==200
    assert call(h,query='다른 제품',request_id=delivery)['statusCode']==409
    assert member_usage(h)==[dict(status='completed')]
    assert len(h.product_http)==len(h.product_secret)==1


def test_unknown_holds_member_reservation_without_repeat_or_refund(lookup):
    h=lookup;h.product_failure=True;delivery='12345678-1234-4234-8234-123456789012'
    assert call(h,request_id=delivery)['statusCode']==503
    assert member_usage(h)==[dict(status='reserved')]
    assert call(h,request_id=delivery)['statusCode']==409
    assert member_usage(h)==[dict(status='reserved')] and len(h.product_http)==1


def test_provider_auth_denial_has_safe_diagnostic_and_no_followup_sdk(lookup,monkeypatch,caplog):
    from skin_engine.app_public_product_provider import ProductProviderFailure
    h=lookup;marked=[]
    def rejected(provider,*args):
        marked.append(len(h.rds.calls));provider._operation._quarantine()
        raise ProductProviderFailure('provider_result_unconfirmed',401)
    monkeypatch.setattr(PublicProductProvider,'_send',rejected)
    reply=call(h,query='브랜드 크림 50ml')
    assert reply['statusCode']==503
    assert json.loads(reply['body'])=={'code':'product_search_provider_auth_unavailable'}
    assert len(h.rds.calls)==marked[0]
    assert 'stage=provider_result_unconfirmed http_status=401' in caplog.text
    assert '브랜드' not in caplog.text and 'private-key' not in caplog.text
    assert member_usage(h)==[dict(status='reserved')] and row(h)['in_flight'] is not None


def test_known_no_dispatch_restores_member_unit(lookup):
    h=lookup;h.product_after_secret=lambda:expire(h)
    assert call(h)['statusCode']==401
    assert member_usage(h)==[dict(status='cancelled')]
    assert row(h)['debit_micro_usd']==0 and not h.product_http


def test_member_lost_after_confirmed_provider_result_refunds_unit_not_provider_cost(lookup):
    h=lookup;h.product_after_http=lambda:expire(h)
    assert call(h)['statusCode']==401
    assert member_usage(h)==[dict(status='failed')] and row(h)['debit_micro_usd']==13680


def test_empty_candidates_refund_member_unit_but_keep_confirmed_provider_cost(lookup):
    h=lookup;h.product_payload=payload()
    # Keep a valid completed search + assistant schema, with no candidate.
    item=next(x for x in h.product_payload['output'] if x['type']=='message')
    for content in item['content']:
        if content['type']=='output_text':content['text']='{"candidates":[]}'
    result=call(h)
    assert result['statusCode']==200,result
    assert json.loads(result['body'])['candidates']==[]
    assert member_usage(h)==[dict(status='failed')] and row(h)['debit_micro_usd']==13680


def test_member_limit_exhausted_before_key_provider_or_financial_reservation(lookup):
    h=lookup;assert call(h)['statusCode']==200
    h.db.execute("""INSERT INTO service.app_quota_usage(account_ref,operation_ref,allocation_ref,feature,status,created_at,settled_at)
      SELECT account_ref,'sha256:'||encode(sha256(convert_to('synthetic-extra-'||n,'UTF8')),'hex'),allocation_ref,feature,'completed',created_at,settled_at
      FROM service.app_quota_usage CROSS JOIN generate_series(1,14) n WHERE feature='ai_product_lookup'""")
    before=row(h)['attempt_count'];assert call(h)['statusCode']==429
    assert row(h)['attempt_count']==before and len(h.product_http)==len(h.product_secret)==1
    assert len(member_usage(h))==15


def test_reserve_role_cannot_directly_update_or_settle_other_feature_or_terminal(lookup):
    h=lookup;assert call(h)['statusCode']==200
    assert not h.db.execute("SELECT has_column_privilege('miray_public_loop_worker_reserver','service.app_quota_usage','status','UPDATE') ok").fetchone()['ok']
    usage=h.db.execute("SELECT account_ref,operation_ref FROM service.app_quota_usage WHERE feature='ai_product_lookup'").fetchone()
    with pytest.raises(Exception):
        with h.db.transaction():
            h.db.execute('SET LOCAL ROLE miray_public_loop_worker_reserver')
            h.db.execute('SELECT app_public_product_control.settle_member(%s,%s,%s)',(usage['account_ref'],usage['operation_ref'],'failed'))
    assert member_usage(h)==[dict(status='completed')]


@pytest.mark.parametrize('phase',['reserve','transfer','settle'])
def test_actual_member_commit_lost_ack_never_calls_sdk_after_unknown(lookup,monkeypatch,phase):
    h=lookup;marked=set();execute=h.rds.execute_statement;commit=h.rds.commit_transaction
    def observe(**kw):
        sql=kw['sql']
        if (phase=='reserve' and 'INSERT INTO service.app_quota_usage' in sql) or (phase=='settle' and 'settle_member(' in sql) or (phase=='transfer' and 'record_member_transfer(' in sql):marked.add(kw['transactionId'])
        return execute(**kw)
    def lose(**kw):
        result=commit(**kw)
        if kw['transactionId'] in marked:raise TimeoutError('synthetic actual COMMIT ACK loss')
        return result
    monkeypatch.setattr(h.rds,'execute_statement',observe);monkeypatch.setattr(h.rds,'commit_transaction',lose)
    assert call(h)['statusCode']==503
    assert h.rds.calls[-1][0]=='commit'
    assert member_usage(h)==[dict(status='completed' if phase=='settle' else 'reserved')]
    assert len(h.product_http)==(1 if phase=='settle' else 0)


def test_quota_status_uses_same_original_completed_ledger(lookup):
    h=lookup;assert call(h)['statusCode']==200
    status=h.raw_call('GET','/api/v1/app/quota-status')
    feature=next(x for x in status['features'] if x['feature']=='ai_product_lookup')
    assert (feature['used'],feature['pending'],feature['remaining'],feature['limit'])==(1,0,14,15)


@pytest.mark.parametrize('delivery',[None,'not-a-uuid','12345678-1234-1234-8234-123456789012'])
def test_invalid_delivery_id_rejected_before_database(lookup,delivery):
    h=lookup;before=len(h.rds.calls)
    event=dict(rawPath=PATH,rawQueryString='',requestContext=dict(http=dict(method='POST')),headers={'Authorization':'Bearer '+h.token},isBase64Encoded=False,body=json.dumps(dict(version=h.product_policy['version'],query='브랜드 크림',request_id=delivery,transfer_consent={'version':load('app_public_product_transfer_review')['version'],'accepted':True})))
    assert h.app.dispatch(event)['statusCode']==422
    assert len(h.rds.calls)==before and not h.product_http


@pytest.mark.parametrize('consent',[None,False,{}, {'version':'old','accepted':True},{'version':load('app_public_product_transfer_review')['version'],'accepted':False},{'version':load('app_public_product_transfer_review')['version'],'accepted':1}])
def test_no_separate_transfer_consent_never_reads_key_or_reserves(lookup,consent):
    h=lookup;before=len(h.rds.calls)
    assert call(h,consent=consent)['statusCode']==428
    assert len(h.rds.calls)==before and not h.product_http and not h.product_secret and member_usage(h)==[]


def test_transfer_receipt_is_original_quota_metadata_not_search_payload(lookup):
    h=lookup;assert call(h)['statusCode']==200
    receipt=h.db.execute("SELECT product_transfer_notice_version,product_transfer_accepted_at>=created_at AS chronological FROM service.app_quota_usage WHERE feature='ai_product_lookup'").fetchone()
    assert receipt==dict(product_transfer_notice_version=load('app_public_product_transfer_review')['version'],chronological=True)
    assert not h.db.execute("SELECT has_column_privilege('miray_public_loop_worker_reserver','service.app_quota_usage','product_transfer_notice_version','UPDATE') ok").fetchone()['ok']


def test_missing_transfer_declaration_rejected_before_database(lookup):
    h=lookup;before=len(h.rds.calls)
    event=dict(rawPath=PATH,rawQueryString='',requestContext=dict(http=dict(method='POST')),headers={'Authorization':'Bearer '+h.token},isBase64Encoded=False,body=json.dumps(dict(version=h.product_policy['version'],query='브랜드 크림',request_id='12345678-1234-4234-8234-123456789012')))
    reply=h.app.dispatch(event);assert reply['statusCode']==428
    assert len(h.rds.calls)==before and not h.product_http and not h.product_secret


def product_only_call(h,query='브랜드 크림',**extra):
    from uuid import uuid4
    request=dict(version=h.product_policy['version'],query=query,request_id=str(uuid4()),
                 query_scope=load('app_product_query_input')['query_scope'])
    request.update(extra)
    event=dict(rawPath=PATH,rawQueryString='',requestContext=dict(http=dict(method='POST')),
               headers={'Authorization':'Bearer '+h.token},isBase64Encoded=False,body=json.dumps(request))
    return h.app.dispatch(event)


def test_product_only_lookup_does_not_fabricate_transfer_consent(lookup):
    h=lookup
    assert product_only_call(h)['statusCode']==200
    assert len(h.product_http)==1 and member_usage(h)[0]['status']=='completed'
    receipt=h.db.execute("SELECT product_transfer_notice_version,product_transfer_accepted_at FROM service.app_quota_usage WHERE feature='ai_product_lookup'").fetchone()
    assert receipt=={'product_transfer_notice_version':None,'product_transfer_accepted_at':None}
    assert not any('record_member_transfer(' in kw.get('sql','') for method,kw in h.rds.calls[h.product_start:])


@pytest.mark.parametrize('query',['person@example.com','０１０－１２３４－５６７８','내 피부가 건조해요','저는 따가워요','향료 알레르기 있어요','https://example.com/profile'])
def test_product_only_personal_context_rejected_before_any_member_or_provider_call(lookup,query):
    h=lookup;before=len(h.rds.calls)
    assert product_only_call(h,query)['statusCode']==422
    assert len(h.rds.calls)==before and not h.product_http and not h.product_secret


@pytest.mark.parametrize('extra',[{'skin_state':{'dryness':'current'}},{'account_ref':'sha256:'+'a'*64},
                                 {'transfer_consent':{'accepted':True}},{'query_scope':'anything'}])
def test_product_only_envelope_never_accepts_user_context_or_mixed_consent_mode(lookup,extra):
    h=lookup;before=len(h.rds.calls)
    assert product_only_call(h,**extra)['statusCode']==422
    assert len(h.rds.calls)==before and not h.product_http
