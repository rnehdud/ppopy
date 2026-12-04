"""Signed synthetic Google credentials and real isolated PostgreSQL; no AWS."""
import hashlib
import hmac
import json
from urllib.parse import parse_qs

import pytest

from test_app_public_google_capture import google_public, CODE, REFRESH
from test_app_public_member_composition import public_member, request
from test_app_google_identity import google_tokens
from skin_engine.app_account_postgres import PostgresAccountRepository
from skin_engine.app_account_session import AccountSessionService
from skin_engine.app_google_identity import GoogleIdTokenVerifier
from skin_engine.app_provider_identity import ProviderIdentityNormalizer
from skin_engine.app_public_data_api import PublicRequestDataApi
from skin_engine.app_public_provider_http import PublicLoginProviderHTTP
from skin_engine.app_public_dispatch import PublicAuthDispatcher
from skin_engine.app_server_verifiers import PostgresBearerSessionVerifier
from skin_engine.app_cli_google_login import PublicCliGoogleCapture, PublicCliGoogleLoginRoute
import skin_engine.app_cli_google_login as cli


@pytest.fixture
def cli_google(google_public,google_tokens,monkeypatch):
    h=google_public
    config={**cli.cli_policy(),'runtime_enabled':True}
    original=cli.load
    monkeypatch.setattr(cli,'load',lambda key:config if key=='app_cli_browser_login' else h.configs.get(key,original(key)))
    issue,_,_=google_tokens
    client_id=h.configs['app_login_plan']['google_login']['server_oauth_client_id']
    forms=[]
    original_oauth=PublicLoginProviderHTTP.oauth
    def oauth(self,*args,**kwargs):
        forms.append(parse_qs(kwargs['data'].decode(),keep_blank_values=True))
        return original_oauth(self,*args,**kwargs)
    monkeypatch.setattr(PublicLoginProviderHTTP,'oauth',oauth)
    def handle(event,operation):
        db=PublicRequestDataApi(h.rds,operation=operation,purpose='account')
        http=PublicLoginProviderHTTP(operation=operation)
        normalizer=ProviderIdentityNormalizer('google',verify_credential=GoogleIdTokenVerifier(
            audience=client_id,request=http.google_certificates),reference_key=b's'*32)
        capture=PublicCliGoogleCapture(db,operation=operation,http=http,kms_client=h.kms,
            client_secret='synthetic-public-google-client-secret',normalizer=normalizer,
            code_reference_key=hmac.new(b's'*32,b'poppy:original-google-code-reference:v1',hashlib.sha256).digest())
        route=PublicCliGoogleLoginRoute(session_verifier=PostgresBearerSessionVerifier(db.execute),
            google_identity=normalizer,accounts=AccountSessionService(PostgresAccountRepository(
                db.execute,db.begin,db.commit,db.rollback)),token_capture=capture)
        return route.handle({**event,'rawPath':config['path']})
    routes=dict(h.app._routes);routes[('POST','/api/v1/app/auth/google')]=handle
    app=PublicAuthDispatcher(context=h.app._context,routes=routes)
    def login(**changes):
        payload={'id_token':issue(aud=client_id),'authorization_code':CODE}
        payload.update(changes)
        return app.dispatch(request('POST','/api/v1/app/auth/google',payload,token=h.old))
    h.cli_login,h.cli_config,h.cli_forms=login,config,forms
    return h


def test_pc_origin_reuses_account_capture_without_fabricated_native_owner(cli_google):
    h=cli_google;result=h.cli_login()
    assert result['statusCode']==200,result
    receipt=json.loads(result['body'])
    assert set(receipt)=={'session_token','expires_at'}
    assert receipt['session_token']!=h.old
    assert h.cli_forms[0]['redirect_uri']==['http://127.0.0.1:8765']
    row=h.db.execute('SELECT provider,ciphertext FROM identity.app_provider_revocation_token').fetchone()
    assert row['provider']=='google' and REFRESH.encode() not in bytes(row['ciphertext'])
    assert h.state['exchanges']==1
    assert CODE not in result['body'] and REFRESH not in result['body']
    assert h.cli_login()['statusCode']==401
    assert h.state['exchanges']==1


@pytest.mark.parametrize('failure',['wrong_subject','timeout','omit_refresh'])
def test_failed_exchange_does_not_bind_or_replay(cli_google,failure):
    h=cli_google;h.state[failure]=True
    assert h.cli_login()['statusCode']==503
    assert h.cli_login()['statusCode']==503
    assert h.state['exchanges']==1
    assert h.db.execute('SELECT count(*) AS n FROM identity.app_auth_binding').fetchone()['n']==0


def test_pc_route_remains_off_until_explicit_runtime_selection(cli_google):
    h=cli_google;h.cli_config['runtime_enabled']=False
    assert h.cli_login()['statusCode']==503
    assert h.state['exchanges']==0


def test_browser_cannot_supply_secret_or_redirect(cli_google):
    h=cli_google
    assert h.cli_login(redirect_uri='https://attacker.test')['statusCode']==400
    assert h.cli_login(client_secret='not-allowed')['statusCode']==400
    assert h.state['exchanges']==0


def test_cli_identity_is_server_derived_and_old_session_rejected(cli_google):
    from skin_engine.app_cli_entry import CliDispatcher,compose_cli_routes
    h=cli_google;receipt=json.loads(h.cli_login()['body']);token=receipt['session_token']
    def clients(service):
        assert service=='rds-data'
        return h.rds
    app=CliDispatcher(context=h.app._context,routes=compose_cli_routes(h.app._context,clients))
    value=app.dispatch(request('GET','/api/v1/app/auth/cli/session',token=token))
    assert value['statusCode']==200,value
    actual=json.loads(value['body'])
    account=h.db.execute('''SELECT m.account_ref FROM service.app_account_participant m
        JOIN service.participant_session p USING(participant_id) WHERE p.token_digest=%s''',
        (hashlib.sha256(token.encode()).digest(),)).fetchone()['account_ref']
    assert actual['account_ref']==account and actual['active'] is True
    assert set(actual)=={'account_ref','expires_at','active'}
    assert app.dispatch(request('GET','/api/v1/app/auth/cli/session',token=h.old))['statusCode']==401
    assert app.dispatch(request('GET','/api/v1/app/auth/cli/session',{'account_ref':account},token=token))['statusCode']==400


def test_deployment_composer_uses_existing_signup_and_private_provider_capture(cli_google,google_tokens):
    from skin_engine.app_cli_entry import CliDispatcher,compose_cli_routes
    h=cli_google
    services={'rds-data':h.rds,'kms':h.kms}
    routes=compose_cli_routes(h.app._context,services.__getitem__)
    routes.update(cli.compose_cli_google_login_route(context=h.app._context,client_factory=services.__getitem__,
        subject_key=b's'*32,client_secret_loader=lambda operation:'synthetic-public-google-client-secret'))
    app=CliDispatcher(context=h.app._context,routes=routes)
    path=h.cli_config['path']
    anonymous=request('POST',path);anonymous['headers']={}
    assert app.dispatch(anonymous)['statusCode']==401
    assert h.state['exchanges']==0
    issue,_,_=google_tokens
    payload={'id_token':issue(aud=h.configs['app_login_plan']['google_login']['server_oauth_client_id']),
             'authorization_code':CODE}
    result=app.dispatch(request('POST',path,payload,token=h.old))
    assert result['statusCode']==200,result
    assert h.state['exchanges']==1
    assert set(json.loads(result['body']))=={'session_token','expires_at'}
