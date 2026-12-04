"""One reservation's Apple signature or Kakao unlink key; no login keys."""
from datetime import datetime,timezone
import json
import re
from types import SimpleNamespace

from .app_public_login_material import PublicLoginMaterial
from .app_public_reserved_provider_token import PublicReservedProviderToken
from .app_public_worker_sdk import PublicWorkerSDKClients
from .config_loader import load


def _binding():
    p=load('app_public_worker_secret_binding_review')
    if (set(p)!={'version','scope','references'} or p['version']!='1.0.0-public-worker-secret-binding-review-20261020'
            or p['scope']!='reserved_public_provider_only_not_login_or_native_owner'
            or type(p['references']) is not dict or set(p['references'])!={'kakao'}):
        raise PermissionError('fixed public unlink material binding required')
    return p


class PublicWorkerMaterial(PublicLoginMaterial):
    def __init__(self,*,reservation,clients,clock=lambda:datetime.now(timezone.utc)):
        if (type(reservation) is not PublicReservedProviderToken or reservation._provider not in ('apple','kakao')
                or type(clients) is not PublicWorkerSDKClients or clients._operation is not reservation._operation
                or not callable(clock)):
            raise TypeError('same reserved Apple/Kakao worker credential required')
        reservation.check();self._reservation=reservation;self._operation=reservation._operation
        self._clock=clock;self._failed=False;self._used=set();self._snapshot=self._current_snapshot()
        raw=clients('secretsmanager')
        def read(**kwargs):
            self._check();self._operation._count_sdk('secretsmanager','get_secret_value')
            try:return raw.get_secret_value(**kwargs)
            except Exception:
                self._operation._quarantine()
                raise RuntimeError('worker material response unconfirmed') from None
        self._client=SimpleNamespace(meta=raw.meta,get_secret_value=read)

    def __repr__(self):return '<PublicWorkerMaterial redacted>'

    def _current_snapshot(self):
        return json.dumps([_binding(),load('app_public_secret_binding_review'),load('app_login_plan')],sort_keys=True,allow_nan=False)

    def _check(self):
        if self._failed:raise PermissionError('worker material unavailable')
        self._reservation.check()
        if self._current_snapshot()!=self._snapshot:raise PermissionError('original worker material binding changed')
        if hasattr(self,'_client'):
            meta=self._client.meta;c=meta.config
            if (meta.region_name!='ap-northeast-2' or meta.service_model.service_name!='secretsmanager'
                    or meta.endpoint_url!='https://secretsmanager.ap-northeast-2.amazonaws.com'
                    or c.region_name!='ap-northeast-2' or type(c.retries.get('total_max_attempts')) is not int
                    or c.retries['total_max_attempts']!=1 or c.connect_timeout!=3 or c.read_timeout!=3
                    or c.proxies!={} or c.signature_version!='v4'):
                raise PermissionError('original bounded worker material transport changed')

    def _reference(self,purpose):
        if purpose!=self._reservation._provider:raise PermissionError('worker cannot read login or native owner material')
        if purpose=='apple':return load('app_public_secret_binding_review')['references']['apple']
        return _binding()['references']['kakao']

    def _once(self,purpose,parse):
        self._reference(purpose)
        try:return super()._once(purpose,parse)
        except Exception:
            self._operation._quarantine()
            raise RuntimeError('reserved provider material unconfirmed; stopped') from None

    def kakao_admin_key(self):
        def parse(value,ref):
            if (set(value)!={'version','environment','purpose','app_id','allowed_API','key'}
                    or type(value['app_id']) is not int or value['app_id']!=load('app_login_plan')['kakao_login']['expected_app_id']
                    or value['allowed_API']!='kakao_login_unlink_only' or type(value['key']) is not str
                    or re.fullmatch('[A-Za-z0-9_-]{16,256}',value['key']) is None):
                raise ValueError('same public app unlink-only key required')
            return value['key']
        return self._once('kakao',parse)
