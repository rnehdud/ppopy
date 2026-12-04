"""Fixed login-only provider HTTP, bound to one admitted public request.

No TEST context conversion, secret loading, login completion or unlink authority.
Reuse of the wire implementation preserves exact endpoints, bounded bodies,
single-attempt HTTPS, no redirects and no environment proxy discovery.
"""
import hashlib
import json

from .app_provider_http_contract import transport_policy
from .app_public_dispatch import PublicRequestOperation
from .app_withdrawal_provider_http import _BoundedProviderHTTP


def _identity(policy):
    return hashlib.sha256(json.dumps(policy,sort_keys=True,separators=(',',':')).encode()).hexdigest()


class PublicLoginProviderHTTP(_BoundedProviderHTTP):
    def __init__(self, *, operation):
        if type(operation) is not PublicRequestOperation or operation._operation!='new_login':
            raise TypeError('public new-login dispatch operation required')
        operation.check()
        self._operation=operation
        self._contract=_identity(transport_policy())
        self._uncertain=False
        self._initialize_transport()

    def __repr__(self):return '<PublicLoginProviderHTTP redacted>'

    def _require_active(self):
        if self._uncertain:raise RuntimeError('provider result unconfirmed; transport stopped')
        self._operation.check()
        if _identity(transport_policy())!=self._contract:
            raise RuntimeError('provider wire contract changed')

    def _policy(self):
        return transport_policy()

    def _send(self,key,*,headers=None,data=None):
        self._require_active()
        if key not in {'apple_keys','google_certificates','apple_exchange','google_exchange','kakao_verify'}:
            raise PermissionError('login request cannot unlink a provider')
        return super()._send(key,headers=headers,data=data)

    def _invoke(self, callback):
        self._require_active()
        try:return callback()
        except Exception:
            self._uncertain=True
            raise

    def apple_keys(self):
        return self._invoke(super().apple_keys)

    def google_certificates(self,*args,**kwargs):
        return self._invoke(lambda:super(PublicLoginProviderHTTP,self).google_certificates(*args,**kwargs))

    def oauth(self,*args,**kwargs):
        return self._invoke(lambda:super(PublicLoginProviderHTTP,self).oauth(*args,**kwargs))

    def kakao_verify(self,*args,**kwargs):
        return self._invoke(lambda:super(PublicLoginProviderHTTP,self).kakao_verify(*args,**kwargs))
