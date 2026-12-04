"""Fixed single revoke request from authenticated original reserved plaintext."""
import hashlib
import json
import re
from urllib.parse import urlencode

from .app_provider_http_contract import transport_policy
from .app_public_provider_http import _identity
from .app_public_reserved_provider_token import PublicReservedProviderToken
from .app_public_worker_material import PublicWorkerMaterial
from .app_withdrawal_provider_http import _BoundedProviderHTTP,_unique
from .config_loader import load


class PublicReservedProviderHTTP(_BoundedProviderHTTP):
    def __init__(self,*,reservation):
        if type(reservation) is not PublicReservedProviderToken:raise TypeError('committed public reservation required')
        reservation.check();self._reservation=reservation;self._contract=_identity(transport_policy());self._wire=None
        self._initialize_transport()

    def __repr__(self):return '<PublicReservedProviderHTTP redacted>'
    def _policy(self):return transport_policy()
    def _require_active(self):
        self._reservation.check()
        if self._contract!=_identity(transport_policy()):raise PermissionError('original revoke transport changed')

    def _send(self,key,*,headers=None,data=None):
        self._require_active();r=self._reservation
        if (key!=dict(apple='apple_revoke',google='google_revoke',kakao='kakao_unlink')[r._provider]
                or r._dispatch_started is not True or r._plaintext_sha256 is None or self._calls!=0
                or self._wire!=(key,headers,data)):
            raise PermissionError('one reserved original revoke request only')
        return super()._send(key,headers=headers,data=data)

    def revoke(self,plaintext,*,material=None):
        self._require_active();r=self._reservation;p=self._policy()
        if (type(plaintext) is not bytes or hashlib.sha256(plaintext).hexdigest()!=r._plaintext_sha256
                or (r._provider=='google' and material is not None)
                or (r._provider!='google' and (type(material) is not PublicWorkerMaterial or material._reservation is not r))):
            raise PermissionError('same decrypted reserved credential and material required')
        # Authenticated Kakao plaintext was produced by the verified public
        # capture. Its AEAD binds this original subject/app/revision; the worker
        # never fetches the login subject HMAC key to re-normalize an identity.
        target=None
        if r._provider=='kakao':
            value=json.loads(plaintext,object_pairs_hook=_unique)
            if (type(value) is not dict or set(value)!={'version','app_id','user_id'}
                    or type(value['version']) is not int or value['version']!=1
                    or type(value['app_id']) is not int or value['app_id']!=load('app_login_plan')['kakao_login']['expected_app_id']
                    or type(value['user_id']) is not str or re.fullmatch('[1-9][0-9]{0,18}',value['user_id']) is None
                    or int(value['user_id'])>=2**63):raise ValueError('original authenticated Kakao app target required')
            target=value['user_id']
        elif (not 16<=len(plaintext)<=4096 or re.fullmatch('[A-Za-z0-9._~+/=-]+',plaintext.decode('ascii')) is None):
            raise ValueError('authenticated bounded refresh token required')
        r._once('_dispatch_started')
        try:
            if r._provider=='kakao':
                headers={'Authorization':'KakaoAK '+material.kakao_admin_key(),
                    'Accept':'application/json','Content-Type':'application/x-www-form-urlencoded;charset=utf-8'}
                data=urlencode(dict(target_id_type='user_id',target_id=target)).encode()
                self._wire=('kakao_unlink',headers,data)
                response=super().kakao_admin_unlink(p['urls']['kakao_unlink'],headers=headers,
                    data=data,timeout=3,allow_redirects=False)
            else:
                form=dict(token=plaintext.decode('ascii'))
                if r._provider=='apple':form.update(client_id=r._original['client_id'],
                    client_secret=material.apple_client_secret(),token_type_hint='refresh_token')
                headers={'Content-Type':'application/x-www-form-urlencoded','Accept':'application/json'}
                data=urlencode(form).encode('ascii');self._wire=(r._provider+'_revoke',headers,data)
                response=super().oauth(p['urls'][r._provider+'_revoke'],headers=headers,
                    data=data,timeout=3,allow_redirects=False)
            ack=type(response.status_code) is int and response.status_code==200 and type(response.content) is bytes
            if r._provider=='apple':ack=ack and response.content==b''
            elif r._provider=='kakao':
                value=json.loads(response.content,object_pairs_hook=_unique)
                ack=ack and type(value) is dict and set(value)=={'id'} and type(value['id']) is int and str(value['id'])==target
            self._require_active()
        except Exception:ack=False
        finally:self._wire=None
        if not ack:
            r._operation._quarantine();return False
        object.__setattr__(r,'_acknowledged',True)
        return True

    def oauth(self,*args,**kwargs):raise PermissionError('use original reserved revoke entry only')
    def kakao_admin_unlink(self,*args,**kwargs):raise PermissionError('use original reserved target entry only')
    def kakao_unlink(self,*args,**kwargs):raise PermissionError('same-user bearer unlink is not worker authority')
