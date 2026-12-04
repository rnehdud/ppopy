"""Google helpers reuse the exact existing source/account ownership guard.

No new DB credential or direct cipher read privilege for the caller. Each read
or mutation revalidates the Google-specific function body/owner/config/ACL.
"""
import re
from .app_stored_apple_token_repository import StoredAppleTokenRepository
from .config_loader import load


def policy():
    p = load('app_stored_google_token_local')
    expected = dict(version='1.0.0-local-20261018',scope='explicit_TEST_stored_google_token_source_candidate',
        selected=p.get('selected'),runtime_registered=False,public_enabled=False,automatic_retry=False,
        whole_erasure_receipt=False,helper_owner='miray_app_stored_apple_token_service',
        caller='miray_app_withdrawal_account_capability',maximum_revoke_tokens_per_run=1,
        maximum_job_sdk_calls=200,stored_token_helpers=p.get('stored_token_helpers'))
    if (p != expected or any(type(p[k]) is not type(v) for k,v in expected.items())
            or type(p['selected']) is not bool or type(p['stored_token_helpers']) is not dict
            or set(p['stored_token_helpers']) != {'pending','reserve','settle'}
            or any(type(v) is not str or re.fullmatch(r'[0-9a-f]{64}',v) is None for v in p['stored_token_helpers'].values())):
        raise ValueError('exact bounded Google source profile required')
    return p


class StoredGoogleTokenRepository(StoredAppleTokenRepository):
    _provider = 'google'

    def _helper_policy(self):
        return policy()

    def check(self):
        if self._context is not None and not policy()['selected']:
            raise ValueError('Google source helpers require explicit sealed candidate selection')
        super().check()
