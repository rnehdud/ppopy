"""One post-COMMIT wakeup, fixed payload and version, never unlink completion.

Trusted auth composition calls this only after the closure repository returns
its acknowledged result. Default worker/zero-retry receipt pins are unbound.
"""
import hashlib
import json
import re
from weakref import WeakSet

from .app_public_dispatch import PublicRequestOperation
from .app_public_runtime_context import require_public_runtime_context
from .app_public_sdk import PublicSDKClients
from .config_loader import load


def _policy():
    p=load('app_public_worker_wakeup_review')
    expected=dict(version='1.0.0-public-closure-cleanup-20261021',scope='postcommit_public_full_cleanup_queue_not_provider_or_whole_erasure_ack',
        function_arn=p.get('function_arn'),async_retry_zero_receipt_sha256=p.get('async_retry_zero_receipt_sha256'),
        event_source='public_app_closure_cleanup_v1',maximum_SDK_calls=1,required_async_retry_count=0,
        automatic_retry=False,member_fields_in_event=[],queue_ACK_is_provider_ACK=False,whole_erasure_receipt=False)
    encode=lambda value:json.dumps(value,sort_keys=True,separators=(',',':'))
    if (p!=expected or encode(p)!=encode(expected)
            or type(p['function_arn']) is not str or re.fullmatch(r'arn:aws:lambda:ap-northeast-2:000000000000:function:skinanalysis-public-[a-z0-9-]{1,44}:[1-9][0-9]*',p['function_arn']) is None
            or type(p['async_retry_zero_receipt_sha256']) is not str or re.fullmatch(r'[0-9a-f]{64}',p['async_retry_zero_receipt_sha256']) is None):
        raise PermissionError('exact public worker version and zero-retry registration receipt required')
    return p,hashlib.sha256(encode(p).encode()).hexdigest()


class PublicPostCommitWakeup:
    def __init__(self,*,context,clients):
        require_public_runtime_context(context,'member_read')
        if type(clients) is not PublicSDKClients or clients._context is not context:
            raise TypeError('same original public bounded SDK clients required')
        _,self._snapshot=_policy();self._context=context;self._clients=clients;self._used=WeakSet()

    def __call__(self,operation):
        if (type(operation) is not PublicRequestOperation or operation._context is not self._context
                or operation._operation!='account_withdrawal'):
            raise TypeError('same original committed public closure operation required')
        operation.check();p,snapshot=_policy()
        if snapshot!=self._snapshot:raise PermissionError('original public worker binding changed')
        if operation in self._used:raise PermissionError('original closure wakeup already attempted')
        self._used.add(operation)
        result=dict(queue_acknowledged=False,provider_acknowledged=False,whole_deletion_completed=False,
            state='QUEUE_UNCONFIRMED_NO_REPLAY')
        payload=json.dumps(dict(source=p['event_source'],contract=p['version']),sort_keys=True,separators=(',',':')).encode()
        try:
            client=self._clients('lambda');operation.check()
            if _policy()[1]!=self._snapshot:raise PermissionError('original public worker binding changed')
            value=client.invoke(FunctionName=p['function_arn'],InvocationType='Event',LogType='None',Payload=payload)
            # Event 202 acknowledges queueing only. Do not read any response
            # stream, retry, or claim provider success after an unknown result.
            body=value.get('Payload') if type(value) is dict else None
            if body is not None:body.close()
            if (type(value) is dict and value.get('StatusCode')==202
                    and value.get('ResponseMetadata',{}).get('HTTPStatusCode')==202
                    and value.get('FunctionError') is None):
                result.update(queue_acknowledged=True,state='QUEUED_NOT_PROVIDER_ACK')
        except Exception:pass
        return result
