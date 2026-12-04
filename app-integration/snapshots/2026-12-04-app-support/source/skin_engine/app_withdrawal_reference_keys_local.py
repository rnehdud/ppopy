"""Keep login subject identity stable when withdrawal references use a new key.

Keys arrive only from trusted server composition. This module does not read
secrets, rewrite account bindings or grant access to existing auth material.
The optional legacy argument preserves previously reviewed isolated callers;
the request composition requires an explicit, distinct pair.
"""
from .config_loader import load

_EXPECTED = dict(version='1.0.0', scope='withdrawal_reference_key_separation_review',
    runtime_registered=False, operating_secret_access_authorized=False,
    subject_key_purpose='existing_login_provider_subject_HMAC_only_no_binding_rewrite',
    withdrawal_key_purpose='withdrawal_nonce_code_and_journal_HMAC_only',
    selection='explicit_trusted_server_bytes_never_request_or_environment_fallback',
    legacy='omitted_subject_key_retains_original_isolated_same_key_contract',
    minimum_key_bytes=32)


def reference_key_policy():
    p = load('app_withdrawal_reference_keys_local')
    if p != _EXPECTED or any(type(p[k]) is not type(v) for k, v in _EXPECTED.items()):
        raise RuntimeError('withdrawal reference key policy unavailable')
    return p


def subject_reference_key_local(reference_key, subject_reference_key=None):
    p = reference_key_policy()
    if type(reference_key) is not bytes or len(reference_key) < p['minimum_key_bytes']:
        raise ValueError('trusted withdrawal reference key required')
    if subject_reference_key is None:
        return reference_key
    if (type(subject_reference_key) is not bytes or len(subject_reference_key) < p['minimum_key_bytes']
            or subject_reference_key == reference_key):
        raise ValueError('explicit distinct original identity reference key required')
    return subject_reference_key


class WithdrawalReferenceKeysLocal:
    def __init__(self, *, subject_reference_key, withdrawal_reference_key, deployment_context):
        from .app_withdrawal_test_source_context import reviewed_source_context
        if not reviewed_source_context(deployment_context) or subject_reference_key is None:
            raise ValueError('explicit reviewed reference keys required')
        self._context=deployment_context
        self._subject = subject_reference_key_local(withdrawal_reference_key, subject_reference_key)
        self._withdrawal = withdrawal_reference_key

    def __setattr__(self, name, value):
        if hasattr(self, name):
            raise AttributeError('server reference keys are immutable')
        object.__setattr__(self, name, value)

    def __repr__(self): return '<WithdrawalReferenceKeysLocal redacted>'

    def check(self):
        if self._context!='synthetic_test':self._context.check()
        subject_reference_key_local(self._withdrawal, self._subject)
