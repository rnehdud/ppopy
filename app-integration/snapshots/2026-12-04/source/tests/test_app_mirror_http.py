"""Mirror response minimization: no private history/raw questionnaires."""
import json
import pytest
from skin_engine.app_mirror_http import display_projection
from test_kb_member_completion import review,worker,public_member,public_vault

def response(value):return {'statusCode':200,'body':json.dumps(value)}

def test_latest_projection_omits_concern_identifiers_and_raw_answers():
    body={'records':[{'record_ref':'private-record','operation_ref':'private-operation',
        'collected_at':'2026-12-02T14:00:00+00:00','raw_answers':{'allergy':'private'},
        'summary':{'concern':'private concern','routine':'saved routine','result':'saved result'}}],
        'next_cursor':{'private':'cursor'}}
    result=display_projection(response(body));wire=result['body'];value=json.loads(wire)
    assert value=={'version':'poppy-mirror-display-v1','status':'saved','collected_at':'2026-12-02T14:00:00+00:00',
                   'routine':'saved routine','result':'saved result'}
    assert 'private' not in wire and 'allergy' not in wire

def test_empty_and_legacy_summary_are_not_fabricated():
    assert json.loads(display_projection(response({'records':[]}))['body'])['status']=='empty'
    assert json.loads(display_projection(response({'records':[{'collected_at':'unknown'}]}))['body'])['status']=='summary_unavailable'

@pytest.mark.parametrize('value',[{'records':[{},{}]}, {'records':'invalid'},
    {'records':[{'summary':{'concern':'x','routine':'x','result':'x'},'collected_at':'2026-12-02'}]},
    {'records':[{'summary':{'concern':'x','routine':{'private':'object'},'result':'x'},'collected_at':'2026-12-02T00:00:00Z'}]}])
def test_invalid_source_cannot_be_presented_as_a_saved_result(value):
    with pytest.raises(ValueError):display_projection(response(value))

@pytest.mark.parametrize('status',[401,403,500,503])
def test_source_error_payload_is_never_forwarded(status):
    result=display_projection({'statusCode':status,'body':'private payload'})
    assert 'private' not in result['body']
    assert result['statusCode']==(401 if status in (401,403) else 503)


@pytest.mark.parametrize('revocation',['app','device'])
@pytest.mark.parametrize('display_version',['poppy-mirror-display-v1','poppy-mirror-display-v2'])
def test_real_mirror_dispatch_pairs_reads_projection_and_blocks_raw_history(review,tmp_path,monkeypatch,revocation,display_version):
    from pathlib import Path
    from skin_engine.app_mirror_http import MirrorCandidateDispatcher,compose_mirror_routes
    import skin_engine.app_mirror_connection as connection
    from skin_engine.kb_preview.member_http import compose_kb_member_routes
    from skin_engine.kb_preview.release_catalog import ReleaseCatalogBridge
    from test_app_public_dispatch import event,handlers
    from test_app_public_runtime_context import issue
    from test_app_public_member_composition import TOKEN
    from tools.p3_a04_migration import split_sql_statements
    h,s,finish,_,*_=review
    assert finish()['statusCode']==200
    for sql in split_sql_statements((Path(__file__).parents[1]/'db/app/0104_app_mirror_connection_review.sql').read_text()):h.db.execute(sql)
    h.db.execute('GRANT SELECT,INSERT,UPDATE ON service.app_mirror_pairing,service.app_mirror_device TO miray_app_account_service')
    original=connection.load;p={**connection.policy(),'runtime_enabled':True,'display_response_version':display_version}
    monkeypatch.setattr(connection,'load',lambda key:p if key=='app_mirror_connection' else h.configs[key] if key in h.configs else original(key))
    context=issue(h.environment);bridge=ReleaseCatalogBridge(tmp_path/'held.zip')
    clients=lambda name:h.kms if name=='kms' else h.rds
    routes=handlers(lambda *_: (_ for _ in ()).throw(AssertionError('Unexpected route')))
    routes.update(compose_kb_member_routes(context=context,model=None,client_factory=clients,bridge=bridge))
    routes.update(compose_mirror_routes(context=context,client_factory=clients,bridge=bridge,rate_key_loader=lambda _:b'r'*32))
    errors=[]
    original_poll=routes[('POST','/api/v1/app/mirror/token')]
    def poll_with_error(event,operation):
        try:return original_poll(event,operation)
        except Exception as error:errors.append((type(error).__name__,str(error)));raise
    routes[('POST','/api/v1/app/mirror/token')]=poll_with_error
    app=MirrorCandidateDispatcher(context=context,routes=routes)
    def send(suffix,body=None,token=None,method='POST'):
        e=event(method,'/api/v1/app/mirror/'+suffix,None if body is None else json.dumps(body))
        e['requestContext']['http']['sourceIp']='192.0.2.18';e['headers']={'content-type':'application/json'}
        if token:e['headers']['authorization']='Bearer '+token
        return app.dispatch(e)
    started=send('authorization',{'device_name':'합성 미러'});assert started['statusCode']==200,started
    code=json.loads(started['body'])
    approved=send('approval',{'user_code':code['user_code'],'decision':'approve'},TOKEN)
    assert approved['statusCode']==200,approved
    polled=send('token',{'device_code':code['device_code']});assert polled['statusCode']==200,(polled,errors)
    token=json.loads(polled['body'])['access_token']
    payload={'version':display_version,'command':'display'}
    result=send('read',payload,token);assert result['statusCode']==200,result
    result=json.loads(result['body']);assert result['status']=='saved'
    summary=json.loads(s.encoded)['review_summary']
    assert result['routine']==summary['routine'] and result['result']==summary['result']
    assert set(result)=={'version','status','collected_at','routine','result'} | ({'solution','daily'} if display_version.endswith('v2') else set())
    for command in ('read','list','list_summaries','draft','intake'):
        assert send('read',{**payload,'command':command},token)['statusCode']==403
    assert send('read',payload,TOKEN)['statusCode']==401
    listed=send('devices',token=TOKEN,method='GET');assert listed['statusCode']==200,listed
    assert json.loads(listed['body'])['devices'][0]['device_id']==json.loads(polled['body'])['device_id']
    revoked=(send('revoke',{'device_id':json.loads(polled['body'])['device_id']},TOKEN) if revocation=='app'
             else send('session',token=token,method='DELETE'))
    assert revoked['statusCode']==200,revoked
    assert send('read',payload,token)['statusCode']==401
    assert send('session',token=token,method='DELETE')['statusCode']==401
