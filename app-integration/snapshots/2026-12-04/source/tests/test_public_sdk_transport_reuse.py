"""Warm HTTP clients retain no member authority or request lifetime."""
import pytest
from types import SimpleNamespace
from test_app_public_sdk_wakeup import sdk
from test_app_public_runtime_context import issue
from skin_engine.app_public_sdk import PublicSDKClients,PublicSDKTransportPool


def test_warm_requests_share_only_transport_and_closed_request_cannot_reenter(sdk):
    h=sdk
    pool=PublicSDKTransportPool(session_factory=h.clients._factory)
    first=PublicSDKClients(context=h.context,transport_pool=pool)
    client=first('rds-data')
    assert client.meta.config.tcp_keepalive is True
    first.close()
    with pytest.raises(PermissionError):first('rds-data')
    second=PublicSDKClients(context=issue(h.environment),transport_pool=pool)
    assert second('rds-data') is client
    assert h.session_count==1 and len(h.constructed)==1 and h.closed==[]
    assert set(vars(pool))=={'_factory','_session','_clients','_lock'}
    second.close();pool.close()
    assert h.closed==['rds-data']


def test_warm_transport_revalidates_metadata_and_stops_failed_request(sdk):
    h=sdk;pool=PublicSDKTransportPool(session_factory=h.clients._factory)
    first=PublicSDKClients(context=h.context,transport_pool=pool)
    client=first('rds-data');first.close()
    second=PublicSDKClients(context=issue(h.environment),transport_pool=pool)
    client.meta.config.retries={'total_max_attempts':2}
    with pytest.raises(RuntimeError):second('rds-data')
    assert h.closed==['rds-data'] and len(h.constructed)==1
    with pytest.raises(PermissionError):second('kms')
    third=PublicSDKClients(context=issue(h.environment),transport_pool=pool)
    assert third('rds-data') is not client
    assert len(h.constructed)==2
    third.close();pool.close()


def test_warm_kms_timing_hooks_are_installed_once(sdk,monkeypatch):
    import skin_engine.app_request_timing as timing
    h=sdk;pool=PublicSDKTransportPool(session_factory=h.clients._factory);attached=[]
    monkeypatch.setattr(timing,'attach_kms_timing',attached.append)
    for _ in range(3):
        request=PublicSDKClients(context=issue(h.environment),transport_pool=pool)
        request('kms');request.close()
    assert len(attached)==1 and h.closed==[]
    pool.close()


def test_lambda_entry_reuses_transport_and_closes_each_request(sdk,monkeypatch):
    import public_app_lambda as entry
    import skin_engine.app_public_sdk as sdk_module
    import skin_engine.app_public_bootstrap as bootstrap
    import skin_engine.app_public_auth_composition as composition
    import skin_engine.app_public_worker_wakeup as wakeup
    from skin_engine.app_request_timing import record
    h=sdk;pool=PublicSDKTransportPool(session_factory=h.clients._factory);requests=[];clients=[]
    monkeypatch.setattr(sdk_module,'_WARM_TRANSPORTS',pool)
    monkeypatch.setattr(entry,'_engine',lambda:(None,None,None))
    monkeypatch.setattr(entry,'_manifest',lambda:b'fixture')
    monkeypatch.setattr(wakeup,'PublicPostCommitWakeup',lambda **_:None)
    def compose(**kwargs):
        factory=kwargs['client_factory'];requests.append(factory)
        def dispatch(event):
            clients.append(factory('rds-data'));record('db',.01)
            return {'statusCode':200,'headers':{},'body':'{}'}
        return SimpleNamespace(dispatch=dispatch)
    monkeypatch.setattr(composition,'compose_public_auth_routes',compose)
    monkeypatch.setattr(bootstrap,'bootstrap_public_auth',lambda **kw:kw['compose_routes'](issue(h.environment)))
    for _ in range(2):
        response=entry.auth_handler({},SimpleNamespace(invoked_function_arn='fixture'))
        assert response['statusCode']==200 and 'db_calls;desc="1"' in response['headers']['Server-Timing']
    assert clients[0] is clients[1] and len(h.constructed)==1 and h.closed==[]
    assert all(request._closed and not request._clients for request in requests)
    pool.close()
