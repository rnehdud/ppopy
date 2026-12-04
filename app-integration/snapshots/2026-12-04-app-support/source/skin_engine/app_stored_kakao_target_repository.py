"""Kakao encrypted target helpers behind the existing separated source guard."""
import re
from .app_stored_apple_token_repository import StoredAppleTokenRepository
from .config_loader import load


def policy():
    p=load('app_stored_kakao_target_local')
    return validate_policy(p,load('app_login_plan')['kakao_login']['expected_app_id'])


def validate_policy(p,app_id):
    expected=dict(version='1.0.0-local-20261019',scope='explicit_TEST_stored_kakao_target_source_candidate',
        selected=p.get('selected'),runtime_registered=False,public_enabled=False,automatic_retry=False,
        whole_erasure_receipt=False,helper_owner='miray_app_stored_apple_token_service',
        caller='miray_app_withdrawal_account_capability',maximum_revoke_tokens_per_run=1,
        maximum_job_sdk_calls=200,expected_app_id=app_id,
        stored_token_helpers=p.get('stored_token_helpers'),schema_extension_sha256=p.get('schema_extension_sha256'),
        helper_sql_sha256=p.get('helper_sql_sha256'))
    if (p!=expected or any(type(p[k]) is not type(v) for k,v in expected.items())
            or type(p['selected']) is not bool or type(p['stored_token_helpers']) is not dict
            or set(p['stored_token_helpers'])!={'pending','reserve','settle'}
            or any(type(p[k]) is not str or re.fullmatch('[0-9a-f]{64}',p[k]) is None
                for k in ('schema_extension_sha256','helper_sql_sha256'))
            or any(type(v) is not str or re.fullmatch('[0-9a-f]{64}',v) is None for v in p['stored_token_helpers'].values())):
        raise ValueError('exact bounded Kakao source profile required')
    return p


class StoredKakaoTargetRepository(StoredAppleTokenRepository):
    _provider='kakao'

    def _helper_policy(self):return policy()

    def check(self):
        if self._context is not None and not policy()['selected']:
            raise ValueError('Kakao source helpers require explicit sealed selection')
        super().check()

    def reserve(self,*,account_ref,token_ref,client_id):
        if type(client_id) is not str or client_id!=str(policy()['expected_app_id']):
            raise ValueError('same Kakao app required')
        return super().reserve(account_ref=account_ref,token_ref=token_ref,client_id=client_id)
