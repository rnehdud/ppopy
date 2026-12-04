from types import SimpleNamespace
import json
import pytest
from skin_engine.app_public_data_api import PublicDatabaseOutcomeUnconfirmed,_PublicDataApiTransport,_CancelledBegin

class ServiceError(Exception):
    def __init__(self,response):self.response=response


def response(code='DatabaseErrorException',message='ERROR: restricted guard; SQLState: P0001',status=400):
    return dict(Error=dict(Code=code,Message=message),ResponseMetadata=dict(HTTPStatusCode=status,RequestId='PRIVATE_REQUEST_ID'),transactionId='PRIVATE_TX')


def test_sqlstate_labels_only_and_context_still_quarantined():
    calls=[]
    def fail(**kwargs):calls.append(kwargs);raise ServiceError(response(message='PRIVATE_ACCOUNT PRIVATE_SQL; SQLState: 42501'))
    db=SimpleNamespace(_client=SimpleNamespace(execute_statement=fail),_purpose='account',_poisoned=False,_sdk_calls=0,_sdk_seconds=0.0)
    with pytest.raises(PublicDatabaseOutcomeUnconfirmed) as caught:
        _PublicDataApiTransport._call(db,'execute_statement',sql='PRIVATE_SQL')
    text=str(caught.value);labels=json.loads(text.split('; ',2)[2])
    assert labels==dict(http_status=400,service_error_code='DatabaseErrorException',sqlstate='42501',outcome_still_unconfirmed=True,automatic_replay_allowed=False)
    assert db._poisoned and len(calls)==1 and 'PRIVATE' not in text
    assert caught.value.__suppress_context__ is True
    with pytest.raises(RuntimeError):_PublicDataApiTransport._call(db,'execute_statement')
    assert len(calls)==1


@pytest.mark.parametrize('error',[
    TimeoutError('PRIVATE_TOKEN'),ServiceError(response(code='PRIVATE_DYNAMIC_ERROR',message='PRIVATE_ACCOUNT')),
    ServiceError(response(message='PRIVATE_DATA without structured state')),
    ServiceError(response(message='SQLState: ABCDEmore PRIVATE_ACCOUNT')),
    ServiceError(response(message='SQLState: 42501 '+'x'*16384)),
])
def test_no_arbitrary_error_or_payload_is_retained(error):
    safe=PublicDatabaseOutcomeUnconfirmed(error)
    assert 'PRIVATE' not in str(safe) and safe.sqlstate is None
    assert not hasattr(safe,'response') and not hasattr(safe,'original_error')


def test_original_documented_cancelled_begin_keeps_existing_resume_behavior():
    def fail(**kw):raise ServiceError(response(code='DatabaseResumingException'))
    db=SimpleNamespace(_client=SimpleNamespace(begin_transaction=fail),_purpose='account',_poisoned=False,_sdk_calls=0,_sdk_seconds=0.0)
    with pytest.raises(_CancelledBegin):_PublicDataApiTransport._call(db,'begin_transaction',_cancelled_begin=True)
    assert db._poisoned is False
