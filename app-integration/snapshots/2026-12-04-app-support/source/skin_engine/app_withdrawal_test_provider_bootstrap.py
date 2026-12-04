"""Version-pinned provider settings for a separately sealed TEST candidate.

No member credential is persisted. Stored references alone cannot enable the
old closed contract: the new contract must explicitly bind this purpose.
"""
import hashlib
import json
from pathlib import Path
from threading import RLock
from weakref import WeakSet

from .config_loader import load

ROOT = Path(__file__).resolve().parents[1]
CODE_FILES = {
    'skin_engine/app_withdrawal_test_provider_bootstrap.py',
    'skin_engine/app_withdrawal_provider_material_review.py',
    'skin_engine/app_withdrawal_provider_http.py',
}
CONFIG_FILES = {
    'skin_engine/config/app_withdrawal_provider_runtime_review.json',
    'skin_engine/config/app_withdrawal_provider_material_review.json',
    'skin_engine/config/app_withdrawal_provider_http.json',
    'skin_engine/config/app_login_plan.json',
    'skin_engine/config/app_withdrawal_native_admission_review.json',
}


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':')).encode()


def binding_fields():
    p = load('app_withdrawal_provider_runtime_review')
    material = load('app_withdrawal_provider_material_review')
    if (p['version'] != '1.0.0' or p['scope'] != 'sealed_TEST_provider_settings_candidate'
            or any(p[k] is not False for k in ('runtime_registered', 'provider_calls_authorized',
                                              'member_operations_authorized', 'cache'))
            or p['secret_reads'] != 2 or p['automatic_retries'] != 0
            or p['connect_timeout_seconds'] != 5 or p['read_timeout_seconds'] != 15
            or hashlib.sha256(encoded(material)).hexdigest() != p['material_policy_sha256']
            or material['owner_provider_configuration_confirmed'] is not True
            or type(material['references']) is not dict
            or set(material['references']) != {'apple', 'google'}):
        raise ValueError('sealed provider input policy required')
    from .app_withdrawal_provider_material_review import _policy
    from .app_withdrawal_provider_http import policy as http_policy
    _policy()
    login = load('app_login_plan')
    return dict(kind='SEALED_TEST_PROVIDER_SETTINGS_NOT_EXECUTION_APPROVAL',
        material_policy_sha256=p['material_policy_sha256'], storage_receipt=p['storage_receipt'],
        references=material['references'],
        apple_client_id=login['apple_login']['server_client_id'],
        apple_team_id=load('app_withdrawal_native_admission_review')['team_identifier'],
        google_client_id=login['google_login']['server_oauth_client_id'],
        kakao_app_id=login['kakao_login']['expected_app_id'],
        http_policy_sha256=hashlib.sha256(encoded(http_policy())).hexdigest())


def verify_storage_evidence(root=ROOT):
    """Build-time provenance check; never fetch secrets or fabricate a receipt."""
    fields = binding_fields()
    ref = fields['storage_receipt']
    if ref['path'] != 'docs/launch_evidence/ledger/P3-A05-provider-storage-actual-proof-20261015/attempt.json':
        raise ValueError('original storage receipt required')
    raw = (Path(root) / ref['path']).read_bytes()
    if hashlib.sha256(raw).hexdigest() != ref['sha256']:
        raise ValueError('provider storage receipt changed')
    value = json.loads(raw)
    if (value['outcome'] != 'TEST_PROVIDER_SECRETS_STORED_AND_EXACT_VERSION_READBACK_VERIFIED_NO_RUNTIME_ACTIVATION'
            or value['unknown_create'] is not False or value['verified'] != ['apple', 'google']
            or value['SDK_calls'] != 9):
        raise ValueError('actual provider storage unverified')
    for provider, ref in fields['references'].items():
        if value['created'][provider] != dict(ARN=ref['arn'], Name=ref['name'], VersionId=ref['version_id']):
            raise ValueError('provider storage reference mismatch')
    return fields


class TrustedTestProviderSettings:
    __slots__ = ('_settings', '_context', '_binding_digest')

    def __init__(self, *args, **kwargs):
        raise TypeError('use owned version-pinned provider bootstrap')

    def __repr__(self):
        return '<TrustedTestProviderSettings redacted>'

    def __reduce_ex__(self, protocol):
        raise TypeError('provider settings serialization prohibited')

    def __setattr__(self, name, value):
        raise AttributeError('provider settings are immutable')

    def __getattr__(self, name):
        from .app_withdrawal_server_composition_local import WithdrawalProviderSettingsLocal
        if name not in WithdrawalProviderSettingsLocal.__dataclass_fields__:
            raise AttributeError(name)
        self.check(self._context)
        return getattr(self._settings, name)

    def check(self, context):
        if context is not self._context:
            raise ValueError('same sealed provider request context required')
        context.require_provider_admission()
        if self._binding_digest != hashlib.sha256(encoded(binding_fields())).hexdigest():
            raise RuntimeError('sealed provider settings changed')


def require_provider_settings(settings, context):
    if type(settings) is not TrustedTestProviderSettings:
        raise ValueError('trusted version-pinned provider settings required')
    settings.check(context)


class WithdrawalTestProviderBootstrap:
    def __init__(self, *, context, secret_client_factory):
        from .app_withdrawal_test_request_context import WithdrawalTestRequestContext
        if type(context) is not WithdrawalTestRequestContext or not callable(secret_client_factory):
            raise ValueError('sealed member context and owned secret client required')
        context.require_provider_admission()
        self._context, self._sdk = context, secret_client_factory
        self._clients, self._lock = WeakSet(), RLock()

    def build(self):
        client = None
        owned = False
        try:
            self._context.require_active_request()
            self._context.require_provider_admission()
            fields = binding_fields()
            p = load('app_withdrawal_provider_runtime_review')
            from botocore.config import Config
            client = self._sdk('secretsmanager', region_name='ap-northeast-2', config=Config(
                connect_timeout=p['connect_timeout_seconds'], read_timeout=p['read_timeout_seconds'],
                retries={'total_max_attempts': 1}))
            with self._lock:
                if client in self._clients:
                    raise RuntimeError('provider secret client reused')
                owned = True
                self._clients.add(client)
            cfg = client.meta.config
            if (cfg.region_name != 'ap-northeast-2' or cfg.connect_timeout != 5 or cfg.read_timeout != 15
                    or cfg.retries.get('total_max_attempts') != 1 or 'max_attempts' in cfg.retries):
                raise ValueError('bounded provider secret client required')
            responses = {}
            for provider, ref in fields['references'].items():
                self._context.require_active_request()
                responses[provider] = client.get_secret_value(SecretId=ref['arn'],
                    VersionId=ref['version_id'], VersionStage='AWSCURRENT')
            from .app_withdrawal_provider_material_review import parse
            parsed = parse(references=fields['references'], responses=responses, source_context=self._context)
            from .app_withdrawal_provider_http import WithdrawalProviderHTTP
            from .app_withdrawal_server_composition_local import WithdrawalProviderSettingsLocal
            http = WithdrawalProviderHTTP(context=self._context)
            settings = WithdrawalProviderSettingsLocal(apple_client_id=fields['apple_client_id'],
                apple_team_id=fields['apple_team_id'], apple_key_id=fields['references']['apple']['key_id'],
                apple_signing_key=parsed._apple_key, apple_jwks_loader=http.apple_keys,
                google_client_id=fields['google_client_id'], google_client_secret=parsed._google_secret,
                google_certificate_request=http.google_certificates, kakao_app_id=fields['kakao_app_id'],
                kakao_verify_request=http.kakao_verify, kakao_unlink_request=http.kakao_unlink,
                oauth_request=http.oauth)
            self._context.require_active_request()
            result = object.__new__(TrustedTestProviderSettings)
            for name, value in (('_settings', settings), ('_context', self._context),
                                ('_binding_digest', hashlib.sha256(encoded(fields)).hexdigest())):
                object.__setattr__(result, name, value)
            client.close()
            owned = False
            return result
        except Exception:
            if owned:
                try:
                    client.close()
                except Exception:
                    pass
            raise RuntimeError('TEST provider bootstrap unconfirmed') from None
