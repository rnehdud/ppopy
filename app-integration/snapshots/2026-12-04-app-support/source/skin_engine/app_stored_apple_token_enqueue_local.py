"""OFF post-COMMIT wakeup of the existing token worker; no customer data or retry."""
from .config_loader import load
from .app_withdrawal_test_request_context import WithdrawalTestRequestContext,policy as request_policy

EVENT=b'{"source":"scheduled_app_provider_token_revoke"}'


def policy():
    p=load('app_stored_apple_token_enqueue_local')
    expected=dict(version='1.0.0-local-20261017',scope='explicit_TEST_postcommit_token_worker_enqueue_candidate',
        selected=p.get('selected'),runtime_registered=False,public_enabled=False,
        function_arn=request_policy()['target_function_arn'],region='ap-northeast-2',
        event_source='scheduled_app_provider_token_revoke',maximum_SDK_calls=1,
        connect_timeout_seconds=2,read_timeout_seconds=3,maximum_attempts=1,required_async_retry_count=0,
        automatic_retry=False,member_fields_in_event=[],queue_ACK_is_provider_ACK=False,whole_erasure_receipt=False)
    if p!=expected or type(p['selected'])is not bool or any(type(p[k])is not type(v) for k,v in expected.items()):
        raise RuntimeError('exact postcommit wakeup policy required')
    return p


def enqueue(*,context,sdk_factory,method,status_code,close_client=True):
    r=dict(kind='TEST_POSTCOMMIT_TOKEN_WORKER_WAKEUP',state='DISABLED',SDK_calls=0,
        queue_acknowledged=False,provider_acknowledged=False,whole_deletion_completed=False)
    client=None
    try:
        p=policy()
        if not p['selected']:return r
        if type(close_client)is not bool:raise ValueError('explicit SDK ownership required')
        if type(status_code)is not int or (method,status_code) not in {
                ('withdrawal_session_close',200),('account_withdrawal',202)}:
            r['state']='NOT_ELIGIBLE';return r
        if type(context)is not WithdrawalTestRequestContext or not callable(sdk_factory):
            raise ValueError('sealed original committed closure required')
        context.require_provider_admission()
        from botocore.config import Config
        with context.request_scope():
            context.require_active_request()
            client=sdk_factory('lambda',region_name=p['region'],config=Config(
                connect_timeout=p['connect_timeout_seconds'],read_timeout=p['read_timeout_seconds'],
                retries={'total_max_attempts':1},proxies={}))
            c=client.meta.config
            if (c.region_name!=p['region'] or c.connect_timeout!=p['connect_timeout_seconds']
                    or c.read_timeout!=p['read_timeout_seconds'] or c.retries.get('total_max_attempts')!=1
                    or c.proxies!={}):raise ValueError('owned single attempt transport required')
            r['SDK_calls']=1;r['state']='QUEUE_UNCONFIRMED_NO_REPLAY'
            value=client.invoke(FunctionName=p['function_arn'],InvocationType='Event',LogType='None',Payload=EVENT)
            # 202 acknowledges queuing only. The worker's same-event journal
            # and ciphertext absence remain the provider completion authority.
            body=value.get('Payload') if type(value)is dict else None
            if body is not None:body.close()
            if (type(value)is dict and value.get('StatusCode')==202
                    and value.get('ResponseMetadata',{}).get('HTTPStatusCode')==202
                    and value.get('FunctionError')is None):
                r.update(state='QUEUED_NOT_PROVIDER_ACK',queue_acknowledged=True)
    except Exception:r['state']='QUEUE_UNCONFIRMED_NO_REPLAY'
    finally:
        # The normal auth Lambda owns its registered SDK clients until its
        # invocation finally block; the native entry owns this one locally.
        if client is not None and close_client:
            try:client.close()
            except Exception:r['state']='QUEUE_CLIENT_CLOSE_UNCONFIRMED'
    return r
