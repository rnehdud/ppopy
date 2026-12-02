"""Memory-only device pairing and minimal saved-result display, inactive by default.

These are device credentials, never a member bearer or AWS key. This client has
no questionnaire, write, history paging, export or arbitrary API operation.
"""
import json
import re
import time
from datetime import datetime
from pathlib import Path
from urllib.error import HTTPError,URLError
from urllib.request import Request,build_opener,ProxyHandler
from uuid import UUID

from tools.poppy_cloud import Client,NoRedirect,parse_json,ApiError,TOKEN

PROFILE=Path(__file__).resolve().parents[1]/'skin_engine/config/poppy_mirror_client.json'
ROUTES={'start':['POST','/api/v1/app/mirror/authorization'],'poll':['POST','/api/v1/app/mirror/token'],
        'read':['POST','/api/v1/app/mirror/read'],'logout':['DELETE','/api/v1/app/mirror/session']}
SCOPES='routine:read result:read'
ERRORS={'authorization_pending','slow_down','expired_token','access_denied','device_session_required',
        'member_session_required','mirror_not_enabled','public_work_paused','temporarily_unavailable'}

def profile(path=PROFILE):
    p=parse_json(Path(path).read_bytes())
    if (not isinstance(p,dict) or p.get('version')!='poppy-mirror-client-v1' or p.get('enabled') is not True
            or p.get('routes')!=ROUTES or p.get('verification_uri')!='ppopy://mirror/connect'
            or p.get('display_version')!='poppy-mirror-display-v1' or p.get('loopback_port')!=8766):
        raise ValueError('Mirror connection is not activated in this release')
    for key,lo,hi in [('request_timeout_seconds',1,30),('max_response_bytes',1024,8192),
                       ('display_interval_seconds',5,15),('display_stale_seconds',15,30)]:
        if type(p.get(key))is not int or not lo<=p[key]<=hi:raise ValueError('Invalid mirror bounds')
    return p

def qr_svg(uri):
    if not isinstance(uri,str) or not re.fullmatch(r'ppopy://mirror/connect#code=[A-Za-z0-9_-]{32}',uri):
        raise ValueError('Exact Poppy pairing QR required')
    import qrcode
    from qrcode.image.svg import SvgPathFillImage
    return qrcode.make(uri,image_factory=SvgPathFillImage,border=4).to_string().decode()

class MirrorHTTP:
    def __init__(self,origin,p,*,opener=None):
        self.origin=Client(origin,'x'*43).base
        self.p=p;self.http=opener or build_opener(ProxyHandler({}),NoRedirect())
    def __repr__(self):return '<PoppyMirrorHTTP redacted>'
    def call(self,action,body=None,token=None):
        if action not in ROUTES:raise ValueError('Mirror action not allowed')
        if (action in ('read','logout'))!=(token is not None):raise ValueError('Exact device authentication required')
        if token is not None and (not isinstance(token,str) or not TOKEN.fullmatch(token)):raise ValueError('Invalid device token')
        method,path=ROUTES[action];headers={'Content-Type':'application/json','Accept':'application/json','Cache-Control':'no-store'}
        if token:headers['Authorization']='Bearer '+token
        wire=None if body is None else json.dumps(body,allow_nan=False).encode()
        if wire is not None and len(wire)>2048:raise ValueError('Mirror body exceeds limit')
        request=Request(self.origin+path,data=wire,method=method,headers=headers)
        def read(response):
            if response.headers.get_content_type()!='application/json':raise ValueError('Expected JSON')
            raw=response.read(self.p['max_response_bytes']+1)
            if len(raw)>self.p['max_response_bytes']:raise ValueError('Mirror response exceeds limit')
            return parse_json(raw)
        try:
            with self.http.open(request,timeout=self.p['request_timeout_seconds']) as response:return read(response)
        except HTTPError as error:
            code='mirror_request_failed'
            with error:
                try:
                    value=read(error);candidate=value.get('error',value.get('code')) if isinstance(value,dict) else None
                    if isinstance(candidate,str) and candidate in ERRORS:code=candidate
                except (ValueError,UnicodeError):pass
            raise ApiError(error.code,code) from None
        except (URLError,TimeoutError,OSError):
            raise ApiError(None,'mirror_outcome_unconfirmed') from None

def display(value):
    if not isinstance(value,dict) or value.get('version')!='poppy-mirror-display-v1':raise ValueError('Invalid mirror display')
    if value.get('status') in ('empty','summary_unavailable') and set(value)=={'version','status'}:return dict(value)
    if (value.get('status')!='saved' or set(value)!={'version','status','collected_at','routine','result'}
            or any(not isinstance(value[k],str) or len(value[k])>400 for k in ('routine','result'))
            or not isinstance(value['collected_at'],str)):raise ValueError('Exact saved display required')
    stamp=datetime.fromisoformat(value['collected_at'].replace('Z','+00:00'))
    if stamp.tzinfo is None:raise ValueError('Saved timestamp needs timezone')
    return dict(value)

class MirrorSession:
    def __init__(self,http,p,*,clock=time.monotonic,qr=qr_svg):
        self.http=http;self.p=p;self.clock=clock;self.qr=qr
        self._device_code=None;self._token=None;self._until=0;self._next=0;self._interval=5
        self._visible_until=0;self._view={'state':'idle'}
    def __repr__(self):return '<PoppyMirrorSession credentials=redacted>'
    def _clear(self,state):
        self._device_code=None;self._token=None;self._until=0;self._visible_until=0;self._view={'state':state}
    def start(self,name):
        if self._token or self._device_code:raise ValueError('Disconnect or expire the current pairing first')
        if not isinstance(name,str) or not 1<=len(name)<=40 or name!=name.strip() or any(ord(c)<32 or ord(c)==127 for c in name):
            raise ValueError('Invalid device name')
        self._view={'state':'starting'}
        try:
            value=self.http.call('start',{'device_name':name})
            required={'device_code','user_code','verification_number','verification_uri','verification_uri_complete','expires_in','interval'}
            if (not isinstance(value,dict) or set(value)!=required
                    or not isinstance(value['device_code'],str) or not TOKEN.fullmatch(value['device_code'])
                    or not isinstance(value['user_code'],str) or not re.fullmatch('[A-Za-z0-9_-]{32}',value['user_code'])
                    or not isinstance(value['verification_number'],str) or not re.fullmatch('[0-9]{6}',value['verification_number'])
                    or value['verification_uri']!=self.p['verification_uri']
                    or value['verification_uri_complete']!=self.p['verification_uri']+'#code='+value['user_code']
                    or type(value['expires_in'])is not int or not 1<=value['expires_in']<=300
                    or type(value['interval'])is not int or not 5<=value['interval']<=30):raise ValueError('Invalid pairing receipt')
            svg=self.qr(value['verification_uri_complete'])
            self._device_code=value['device_code'];self._until=self.clock()+value['expires_in']
            self._interval=value['interval'];self._next=self.clock()+self._interval
            self._view={'state':'pairing','qr_svg':svg,'verification_number':value['verification_number'],'device_name':name}
        except Exception:
            self._clear('connection_unconfirmed');raise
    def tick(self):
        now=self.clock()
        if (self._device_code or self._token) and now>=self._until:self._clear('expired');return
        if now<self._next:return
        if self._device_code:
            try:
                value=self.http.call('poll',{'device_code':self._device_code})
                if (not isinstance(value,dict) or set(value)!={'access_token','token_type','expires_in','device_id','scope'}
                        or not isinstance(value['access_token'],str) or not TOKEN.fullmatch(value['access_token'])
                        or value['token_type']!='Bearer' or value['scope']!=SCOPES
                        or type(value['expires_in'])is not int or not 1<=value['expires_in']<=43200
                        or str(UUID(value['device_id']))!=value['device_id']):raise ValueError('Invalid device receipt')
                self._token=value['access_token'];self._device_code=None;self._until=self.clock()+value['expires_in']
                self._view={'state':'connected'};self._next=self.clock()
            except ApiError as error:
                if error.code in ('authorization_pending','slow_down'):
                    if error.code=='slow_down':self._interval=min(30,self._interval+5)
                    self._next=self.clock()+self._interval
                else:self._clear('denied' if error.code=='access_denied' else 'connection_unconfirmed')
            except Exception:self._clear('connection_unconfirmed')
            return
        if self._token:
            try:
                # Clear the view while a request can block; the browser also has
                # an independent freshness deadline if this process hangs.
                self._view={'state':'checking'};self._visible_until=0
                value=display(self.http.call('read',{'version':self.p['display_version'],'command':'display'},self._token))
                self._visible_until=min(self._until,self.clock()+self.p['display_stale_seconds'])
                self._view={'state':'connected','display':value}
                self._next=self.clock()+self.p['display_interval_seconds']
            except Exception:self._clear('connection_unconfirmed')
    def view(self):
        now=self.clock()
        if (self._device_code or self._token) and now>=self._until:self._clear('expired')
        value=dict(self._view)
        if 'display' in value:
            remaining=self._visible_until-now
            if remaining<=0:return {'state':'checking'}
            value['display_valid_seconds']=remaining
        if value['state']=='pairing':value['expires_in']=max(0,int(self._until-now))
        return value
    def disconnect(self):
        token=self._token
        self._clear('disconnected')
        if token:
            try:
                if self.http.call('logout',token=token)!={'revoked':True}:raise ValueError('Logout not confirmed')
            except Exception:
                self._view={'state':'disconnect_unconfirmed'}
                raise ValueError('Check the app device list; remote logout was not confirmed') from None
