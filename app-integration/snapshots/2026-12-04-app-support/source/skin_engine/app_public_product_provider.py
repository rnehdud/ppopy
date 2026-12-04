"""One pinned-secret HTTPS attempt under the original public budget admission.

No SDK/client construction at import. No redirects, cookies, proxy discovery,
background jobs, retries or provider request IDs tied to a member. Python/SDK
immutable buffers cannot be guaranteed zeroized. Never log this material.
"""
from datetime import datetime,timezone
from http.client import HTTPSConnection
import json
import re
import ssl
import time

from .app_public_dispatch import PublicRequestOperation
from .app_public_product_budget import PublicProductBudget,protocol_sha256
from .app_public_product_protocol import request_bytes,parse_response_bytes,_rules,_json
from .config_loader import load


class ProductMemberChanged(PermissionError):pass


class ProductProviderFailure(RuntimeError):
    """Safe fixed diagnostic fields; no query, key or provider response body."""
    def __init__(self,stage,http_status=None):
        if stage not in ('credential_lookup_unconfirmed','provider_result_unconfirmed','result_validation_unconfirmed'):
            raise ValueError('fixed product failure stage required')
        self.stage=stage
        self.http_status=http_status if type(http_status) is int and 100<=http_status<=599 else None
        super().__init__('product provider failure; automatic replay prohibited')


def _policy(now):
    p=load('app_public_product_lookup_review')
    if (p.get('version')!='1.2.0-public-product-lookup-20261021' or p.get('scope')!='member_product_name_only_external_identity_candidates'
            or p.get('route')!=dict(method='POST',path='/api/v1/app/products/web-candidates')
            or any(p.get(k) is not False for k in ('automatic_retry','automatic_confirmation','query_persistence','research_enabled'))
            or p.get('secret_name')!='skinanalysis/production/app-product-search/openai-api'
            or p.get('max_request_bytes')!=1024 or p.get('max_response_bytes')!=65536
            or p.get('provider_total_seconds')!=20 or p.get('provider_connect_seconds')!=3 or p.get('provider_max_header_bytes')!=16384):
        raise PermissionError('exact public product lookup policy required')
    wire=load('app_public_product_lookup_http_review')
    if (wire['version']!=p['version'] or wire['routes']['search']!=p['route']
            or wire['max_request_bytes']!=p['max_request_bytes'] or wire['max_response_bytes']!=p['max_response_bytes']
            or wire['candidate_notice']!=_rules(now)['candidate_notice']):
        raise PermissionError('same original public product wire required')
    b=p.get('binding')
    if (type(b) is not dict or set(b)!={'budget_ref','budget_approval_receipt_sha256','protocol_sha256','secret'}
            or type(b['budget_ref']) is not str or re.fullmatch(r'public-[a-z0-9-]{1,90}',b['budget_ref']) is None
            or type(b['budget_approval_receipt_sha256']) is not str or re.fullmatch(r'[a-f0-9]{64}',b['budget_approval_receipt_sha256']) is None
            or b['protocol_sha256']!=protocol_sha256(now=now)):
        raise PermissionError('public product budget/credential binding not prepared')
    ref=b['secret']
    if (type(ref) is not dict or set(ref)!={'name','arn','version_id'} or ref['name']!=p['secret_name']
            or type(ref['arn']) is not str or re.fullmatch(r'arn:aws:secretsmanager:ap-northeast-2:000000000000:secret:'+re.escape(ref['name'])+r'-[A-Za-z0-9]{6}',ref['arn']) is None
            or type(ref['version_id']) is not str or re.fullmatch(r'[A-Za-z0-9-]{32,64}',ref['version_id']) is None):
        raise PermissionError('exact public product credential reference required')
    return p


def _identity(p):return json.dumps(p,sort_keys=True,separators=(',',':'),allow_nan=False)


class PublicProductProvider:
    def __init__(self, *, operation, secrets_client, clock=lambda:datetime.now(timezone.utc), connection_factory=HTTPSConnection, monotonic=time.monotonic):
        if type(operation) is not PublicRequestOperation or operation._operation!='member_intake' or not all(callable(c) for c in (clock,connection_factory,monotonic)):
            raise TypeError('original public intake and trusted transport inputs required')
        operation.check();p=_policy(clock());meta=secrets_client.meta
        if (meta.region_name!='ap-northeast-2' or meta.service_model.service_name!='secretsmanager'
                or meta.endpoint_url!='https://secretsmanager.ap-northeast-2.amazonaws.com'
                or meta.config.retries.get('total_max_attempts')!=1 or meta.config.connect_timeout!=3 or meta.config.read_timeout!=3
                or meta.config.proxies!={}):
            raise ValueError('bounded direct Seoul secret client required')
        self._operation=operation;self._client=secrets_client;self._clock=clock
        self._connection_factory=connection_factory;self._monotonic=monotonic;self._policy=_identity(p);self._used=False;self._confirmed_member_outcome=None

    def __repr__(self):return '<PublicProductProvider redacted>'
    def __reduce_ex__(self,protocol):raise TypeError('private provider serialization prohibited')

    def _check(self):
        self._operation.check();p=_policy(self._clock())
        if _identity(p)!=self._policy:raise PermissionError('original product credential policy changed')
        return p

    def _key(self):
        p=self._check();ref=p['binding']['secret']
        try:
            result=self._client.get_secret_value(SecretId=ref['arn'],VersionId=ref['version_id'],VersionStage='AWSCURRENT')
            self._check()
            if (type(result) is not dict or result.get('ARN')!=ref['arn'] or result.get('Name')!=ref['name']
                    or result.get('VersionId')!=ref['version_id'] or result.get('VersionStages')!=['AWSCURRENT']
                    or result.get('ResponseMetadata',{}).get('HTTPStatusCode')!=200 or 'SecretBinary' in result
                    or type(result.get('SecretString')) is not str or not 1<=len(result['SecretString'].encode())<=8192):
                raise ValueError()
            value=_json(result['SecretString'])
            if (type(value) is not dict or set(value)!={'version','environment','purpose','api_key'}
                    or value['version']!='1.0.0' or value['environment']!='production' or value['purpose']!='public_app_product_search'
                    or type(value['api_key']) is not str or re.fullmatch(r'[A-Za-z0-9_-]{16,4096}',value['api_key']) is None):
                raise ValueError()
            return value['api_key']
        except Exception:
            self._operation._quarantine();raise ProductProviderFailure('credential_lookup_unconfirmed') from None

    def _send(self, body, key):
        p=self._check();deadline=self._monotonic()+p['provider_total_seconds'];connection=None;response=None;http_status=None
        def remaining():
            self._check();value=deadline-self._monotonic()
            if value<=0:raise TimeoutError()
            return value
        try:
            ctx=ssl.create_default_context();ctx.minimum_version=ssl.TLSVersion.TLSv1_2
            # http.client does not discover environment proxies, redirect or
            # retain cookies; the host/path cannot be selected by the request.
            connection=self._connection_factory('api.openai.com',443,timeout=min(p['provider_connect_seconds'],remaining()),context=ctx)
            connection.connect();transport_socket=connection.sock;transport_socket.settimeout(remaining())
            connection.request('POST','/v1/responses',body=body,headers={'Authorization':'Bearer '+key,
                'Content-Type':'application/json','Accept':'application/json','Accept-Encoding':'identity','Connection':'close'})
            transport_socket.settimeout(remaining());response=connection.getresponse();http_status=response.status;remaining()
            headers=response.getheaders()
            if sum(len(k.encode())+len(v.encode()) for k,v in headers)>p['provider_max_header_bytes']:raise ValueError()
            selected={}
            for name,value in headers:
                name=name.lower()
                if name in ('content-type','content-length','content-encoding'):
                    if name in selected:raise ValueError()
                    selected[name]=value
            bound=_rules(self._clock())['limits']['maximum_response_bytes']
            length=selected.get('content-length')
            if (response.status!=200 or selected.get('content-type','').split(';')[0].strip().lower()!='application/json'
                    or selected.get('content-encoding','identity').lower()!='identity'
                    or (length is not None and (re.fullmatch(r'[0-9]{1,9}',length) is None or int(length)>bound))):
                raise ValueError()
            chunks=[];size=0
            while True:
                # A Connection: close response owns its socket after stdlib
                # getresponse() detaches HTTPConnection.sock. Keep the original
                # transport reference to enforce the SAME bounded deadline.
                transport_socket.settimeout(remaining());chunk=response.read(min(65536,bound-size+1));remaining()
                if not chunk:break
                if type(chunk) is not bytes:raise ValueError()
                size+=len(chunk)
                if size>bound:raise ValueError()
                chunks.append(chunk)
                # HTTPResponse closes its file/socket as soon as a complete
                # framed body is read. Do not touch that socket for a redundant
                # EOF read after completion. A mismatched Content-Length is
                # still rejected below.
                if callable(getattr(response,'isclosed',None)) and response.isclosed():break
            if length is not None and int(length)!=size:raise ValueError()
            return b''.join(chunks)
        except Exception:
            self._operation._quarantine();raise ProductProviderFailure('provider_result_unconfirmed',http_status) from None
        finally:
            if response is not None:
                close=getattr(response,'close',None)
                if callable(close):
                    try:close()
                    except Exception:pass
            if connection is not None:
                try:connection.close()
                except Exception:pass # Local socket disposal, never another HTTP request.

    def lookup(self,query,*,budget,reservation,authority):
        if self._used:raise PermissionError('provider attempt is not replayable')
        self._used=True;p=self._check()
        if type(budget) is not PublicProductBudget or budget._operation is not self._operation or budget._ref!=p['binding']['budget_ref'] or not callable(authority):
            raise TypeError('original member-bound public budget required')
        budget.require_pending_reservation(reservation)
        body=request_bytes(query,now=self._clock())
        # Only this known pre-dispatch identity failure permits a full release.
        try:authority()
        except ProductMemberChanged:
            budget.cancel_before_dispatch(reservation);self._confirmed_member_outcome='cancelled';raise
        key=self._key()
        try:authority()
        except ProductMemberChanged:
            budget.cancel_before_dispatch(reservation);self._confirmed_member_outcome='cancelled';raise
        self._check();budget.begin_provider_dispatch(reservation)
        raw=self._send(body,key)
        try:result=parse_response_bytes(raw,now=self._clock())
        except Exception:
            self._operation._quarantine();raise ProductProviderFailure('result_validation_unconfirmed',200) from None
        budget.finish(reservation,completed_usage=result['usage'])
        self._confirmed_member_outcome='failed'
        authority();self._check()
        return dict(provider=result['provider'],auto_confirmed=False,candidates=result['candidates'])
