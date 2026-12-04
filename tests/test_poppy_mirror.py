import json
from pathlib import Path
from uuid import uuid4
import pytest
from tools.poppy_cloud import ApiError
from tools.poppy_mirror import MirrorSession,MirrorHTTP,PROFILE,profile,display,qr_svg
from test_poppy_cloud import Response,Transport

def config():return {**json.loads(PROFILE.read_bytes()),'enabled':True}
def pairing():return {'device_code':'d'*43,'user_code':'u'*32,'verification_number':'012345',
    'verification_uri':'ppopy://mirror/connect','verification_uri_complete':'ppopy://mirror/connect#code='+'u'*32,'expires_in':300,'interval':5}
def credential():return {'access_token':'t'*43,'token_type':'Bearer','expires_in':3600,'device_id':str(uuid4()),'scope':'routine:read result:read'}
def saved():return {'version':'poppy-mirror-display-v1','status':'saved','collected_at':'2026-12-02T14:00:00Z','routine':'합성 루틴','result':'합성 결과'}

class API:
    def __init__(self,*replies):self.replies=list(replies);self.calls=[]
    def call(self,*args,**kwargs):
        self.calls.append((args,kwargs));value=self.replies.pop(0)
        if isinstance(value,Exception):raise value
        return value

def session(*replies):
    clock=[0];api=API(*replies)
    return MirrorSession(api,config(),clock=lambda:clock[0],qr=lambda uri:'<svg>synthetic</svg>'),api,clock

def test_default_is_off_and_qr_contains_only_approval_code():
    with pytest.raises(ValueError):profile()
    svg=qr_svg(pairing()['verification_uri_complete'])
    assert '<svg' in svg and '<path' in svg
    with pytest.raises(ValueError):qr_svg('https://attacker.test')
    value,_,_=session(pairing());value.start('합성 미러');shown=json.dumps(value.view())
    assert 'device_code' not in shown and 'd'*43 not in shown

def test_one_use_pairing_poll_pacing_and_minimal_display():
    value,api,clock=session(pairing(),ApiError(400,'authorization_pending'),credential(),saved())
    value.start('합성 미러');value.tick();assert len(api.calls)==1
    clock[0]=5;value.tick();assert len(api.calls)==2 and value.view()['state']=='pairing'
    clock[0]=9;value.tick();assert len(api.calls)==2
    clock[0]=10;value.tick();assert value.view()=={'state':'connected'}
    value.tick();shown=value.view();assert shown['display']==saved()
    assert 't'*43 not in json.dumps(shown) and 'qr_svg' not in shown
    assert api.calls[-1][0]==('read',{'version':'poppy-mirror-display-v1','command':'display'},'t'*43)
    assert all(call[0][0] not in ('intake','history','portfolio') for call in api.calls)

def test_slow_down_and_expiry_do_not_issue_repeated_start():
    value,api,clock=session(pairing(),ApiError(429,'slow_down'))
    value.start('합성 미러');clock[0]=5;value.tick();clock[0]=10;value.tick()
    assert len(api.calls)==2
    clock[0]=300;value.tick();assert value.view()=={'state':'expired'}
    assert len(api.calls)==2

@pytest.mark.parametrize('failure',[ApiError(None,'mirror_outcome_unconfirmed'),ApiError(403,'access_denied'),{'token_type':'Bearer'}])
def test_unknown_or_invalid_token_response_is_never_replayed(failure):
    value,api,clock=session(pairing(),failure);value.start('합성 미러');clock[0]=5;value.tick()
    assert value.view()['state'] in ('connection_unconfirmed','denied')
    clock[0]=10;value.tick();assert len(api.calls)==2
    assert value._token is None and value._device_code is None

def test_expired_cached_display_and_failed_read_hide_personal_content():
    value,api,clock=session(pairing(),credential(),saved(),ApiError(401,'device_session_required'))
    value.start('합성 미러');clock[0]=5;value.tick();value.tick()
    assert value.view()['display']['result']=='합성 결과'
    clock[0]=26;assert value.view()=={'state':'checking'}
    value.tick();assert value.view()=={'state':'connection_unconfirmed'}
    assert value._token is None

@pytest.mark.parametrize('reply',[{'revoked':True},ApiError(None,'mirror_outcome_unconfirmed'),{'revoked':False}])
def test_disconnect_always_clears_local_display_and_only_claims_confirmed_remote_logout(reply):
    value,api,clock=session(pairing(),credential(),saved(),reply)
    value.start('합성 미러');clock[0]=5;value.tick();value.tick()
    if reply=={'revoked':True}:
        value.disconnect();assert value.view()=={'state':'disconnected'}
    else:
        with pytest.raises(ValueError):value.disconnect()
        assert value.view()=={'state':'disconnect_unconfirmed'}
    assert value._token is None and len(api.calls)==4

def test_transport_has_no_member_route_or_ambient_token():
    transport=Transport(Response(pairing()),Response(credential()),Response(saved()))
    http=MirrorHTTP('https://api.example.test',config(),opener=transport)
    http.call('start',{'device_name':'합성'});http.call('poll',{'device_code':'d'*43})
    http.call('read',{'version':'poppy-mirror-display-v1','command':'display'},'t'*43)
    assert all(call[0].get_header('Authorization') is None for call in transport.calls[:2])
    assert transport.calls[2][0].get_header('Authorization')=='Bearer '+'t'*43
    with pytest.raises(ValueError):http.call('intake',{})
    with pytest.raises(ValueError):http.call('read',{})

def test_raw_or_extra_member_data_is_rejected_even_if_server_returns_it():
    with pytest.raises(ValueError):display({**saved(),'answers':{'private':'data'}})
    with pytest.raises(ValueError):display({**saved(),'collected_at':'2026-12-02'})
