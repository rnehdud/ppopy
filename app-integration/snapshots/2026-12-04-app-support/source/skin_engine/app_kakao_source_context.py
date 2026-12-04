"""Explicit Kakao selection inside the existing sealed TEST request context."""
from .config_loader import load


def kakao_source_context(value):
    if type(value) is str and value=='synthetic_test':return None
    from .app_apple_login_token_local import require_token_context
    from .app_stored_kakao_target_repository import policy as source_policy
    from .app_withdrawal_test_provider_bootstrap import binding_fields
    context=require_token_context(value)
    p=load('app_kakao_login_handoff')
    if (p!={'version':'1.0.0','scope':'explicit_TEST_original_kakao_login_handoff','selected':True,
            'native_owner_proof_version':'1.2.0-kakao-sdk-owner-review'} or type(p['selected']) is not bool
            or not source_policy()['selected']
            or source_policy()['expected_app_id']!=binding_fields()['kakao_app_id']):
        raise ValueError('Kakao source capability registration is not prepared')
    return context
