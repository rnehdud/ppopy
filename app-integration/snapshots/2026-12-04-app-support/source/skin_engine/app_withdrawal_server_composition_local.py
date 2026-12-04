"""Request-owned server composition for the unregistered withdrawal candidate.

The same composition handles all supported providers. Account/provider choice
comes from the original DB binding or committed lookup; never client claims.
Every request owns its Data API scope and returns only after scope cleanup.
No secret lookup, AWS defaults, live route or native registration is performed.
Explicit None provider settings allow only binding, lookup, challenge and record
reads; closure holds before DB admission or a durable close reservation.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from .app_account_withdrawal import PostgresAppAccountWithdrawalRepository
from .app_apple_identity import AppleIdTokenVerifier
from .app_apple_withdrawal_nonce_local import PostgresAppleWithdrawalNonceLocal
from .app_apple_withdrawal_revoke_local import AppleWithdrawalRevokeLocal
from .app_google_identity import GoogleIdTokenVerifier
from .app_google_withdrawal_revoke_local import GoogleWithdrawalRevokeLocal
from .app_kakao_identity import KakaoAccessTokenVerifier
from .app_kakao_withdrawal_http_local import KakaoWithdrawalStatusHTTPLocal
from .app_kakao_withdrawal_lookup_local import PostgresKakaoWithdrawalStatusLookupLocal
from .app_kakao_withdrawal_unlink_local import KakaoWithdrawalUnlinkLocal, PostgresKakaoUnlinkJournalLocal
from .app_provider_identity import ProviderIdentityNormalizer
from .app_provider_revoke_journal_local import PostgresProviderRevokeJournalLocal
from .app_provider_withdrawal_close_local import ProviderWithdrawalCloseLocal, KakaoWithdrawalCloseLocal
from .app_provider_withdrawal_session_binding_local import PostgresWithdrawalBindingLocal
from .app_withdrawal_operation_attempt_local import PostgresWithdrawalOperationAttemptLocal
from .app_withdrawal_operation_requests_local import WithdrawalOperationRequestsLocal
from .app_withdrawal_proof_profile_local import WithdrawalProofProfileLocal
from .app_withdrawal_reference_keys_local import WithdrawalReferenceKeysLocal
from .app_withdrawal_request_factory_local import WithdrawalDataApiRequestFactoryLocal
from .app_withdrawal_route_assembly_local import WithdrawalRouteAssemblyLocal, WithdrawalRouteResponseLocal
from .app_withdrawal_status_http_local import WithdrawalStatusHTTPLocal
from .app_withdrawal_status_lookup_local import PostgresWithdrawalLookupPreparationLocal, PostgresWithdrawalStatusLookupLocal, _lookup
from .config_loader import load
from .app_withdrawal_test_request_context import diagnostic_failure
from tools.p3_a05_retention import _returned_rows

_EXPECTED = dict(version='1.0.0', scope='withdrawal_request_server_composition_review',
    runtime_registered=False, operating_scope_prepared=False, native_plugin_registered=False,
    operating_secret_access_authorized=False, provider_live_calls_authorized=False,
    automatic_retry=False, whole_erasure_receipt=False,
    providers=['apple', 'google', 'kakao'],
    identity='original_login_subject_key_separate_from_withdrawal_nonce_journal_key',
    status_selection='committed_lookup_hash_operation_and_original_expiry_read_only_no_client_provider',
    lifetime='fresh_DB_scope_per_request_no_shared_mutable_invocation_slot',
    activation='separate_source_key_DB_IAM_API_native_and_provider_exact_review_required')


def server_composition_policy():
    p = load('app_withdrawal_server_composition_local')
    if p != _EXPECTED or any(type(p[k]) is not type(v) for k, v in _EXPECTED.items()):
        raise RuntimeError('withdrawal server composition policy unavailable')


@dataclass(frozen=True, repr=False)
class WithdrawalProviderSettingsLocal:
    apple_client_id: str
    apple_team_id: str
    apple_key_id: str
    apple_signing_key: object
    apple_jwks_loader: object
    google_client_id: str
    google_client_secret: str
    google_certificate_request: object
    kakao_app_id: int
    kakao_verify_request: object
    kakao_unlink_request: object
    oauth_request: object

    def __post_init__(self):
        from .app_apple_withdrawal_revoke_local import _APPLE_ID, _OPAQUE
        from .app_apple_identity import _CLIENT_ID
        server_composition_policy()
        if (type(self.apple_client_id) is not str or not _CLIENT_ID.fullmatch(self.apple_client_id)
                or type(self.apple_team_id) is not str or not _APPLE_ID.fullmatch(self.apple_team_id)
                or type(self.apple_key_id) is not str or not _APPLE_ID.fullmatch(self.apple_key_id)
                or not isinstance(self.apple_signing_key, ec.EllipticCurvePrivateKey)
                or not isinstance(self.apple_signing_key.curve, ec.SECP256R1)
                or type(self.google_client_secret) is not str or not _OPAQUE.fullmatch(self.google_client_secret)
                or not all(callable(x) for x in (self.apple_jwks_loader, self.google_certificate_request,
                    self.kakao_verify_request, self.kakao_unlink_request, self.oauth_request))):
            raise ValueError('explicit original provider settings and bounded adapters required')
        GoogleIdTokenVerifier(audience=self.google_client_id, request=self.google_certificate_request)
        KakaoAccessTokenVerifier(expected_app_id=self.kakao_app_id, request=self.kakao_verify_request)

    def __repr__(self): return '<WithdrawalProviderSettingsLocal redacted>'


def _repository(scope, role, cls, **kwargs):
    db = scope.get(role)
    return cls(db.execute, db.begin, db.commit, db.rollback, **kwargs)


class WithdrawalServerCompositionLocal:
    @classmethod
    def from_key_material(cls, *, data_api_factory, key_material, provider_settings, deployment_context):
        from .app_withdrawal_key_material_local import WithdrawalKeyMaterialLocal
        if type(key_material) is not WithdrawalKeyMaterialLocal:
            raise ValueError('typed trusted withdrawal key material required')
        key_material.check()
        return cls(data_api_factory=data_api_factory, reference_keys=key_material._references,
            provider_settings=provider_settings, signing_key=key_material._signing,
            proof_profile=key_material._profile, deployment_context=deployment_context,_key_material=key_material)

    def __init__(self, *, data_api_factory, reference_keys, provider_settings,
                 signing_key, proof_profile, deployment_context,_key_material=None):
        server_composition_policy()
        from .app_withdrawal_test_source_context import reviewed_source_context,require_component_context
        if (not reviewed_source_context(deployment_context)
                or type(data_api_factory) is not WithdrawalDataApiRequestFactoryLocal
                or type(reference_keys) is not WithdrawalReferenceKeysLocal
                or (deployment_context=='synthetic_test' and provider_settings is not None
                    and type(provider_settings) is not WithdrawalProviderSettingsLocal)
                or type(proof_profile) is not WithdrawalProofProfileLocal
                or not isinstance(signing_key, ec.EllipticCurvePrivateKey)):
            raise ValueError('explicit reviewed server request dependencies required')
        require_component_context(deployment_context,data_api_factory,reference_keys,proof_profile)
        if deployment_context!='synthetic_test':
            from .app_withdrawal_key_material_local import WithdrawalKeyMaterialLocal
            if (type(_key_material) is not WithdrawalKeyMaterialLocal or _key_material._context is not deployment_context
                    or reference_keys is not _key_material._references or signing_key is not _key_material._signing
                    or proof_profile is not _key_material._profile):
                raise ValueError('actual TEST server requires original parsed key material and closed provider scope')
            if provider_settings is not None:
                from .app_withdrawal_test_provider_bootstrap import require_provider_settings
                require_provider_settings(provider_settings,deployment_context)
        reference_keys.check()
        proof_profile.require_key(signing_key)
        binding = data_api_factory._binding
        public = signing_key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        if (binding._source_pin != hashlib.sha256(public).hexdigest()
                or binding._restore_pin != proof_profile._pins[2]
                or (provider_settings is not None and provider_settings.apple_signing_key.public_key().public_bytes(
                    serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint) == public)):
            raise ValueError('original source restore and separate Apple signing purpose required')
        self._db, self._keys, self._providers = data_api_factory, reference_keys, provider_settings
        self._key, self._profile, self._public = signing_key, proof_profile, public
        self._context=deployment_context

    def __setattr__(self, name, value):
        if hasattr(self, name): raise AttributeError('server composition is immutable')
        object.__setattr__(self, name, value)

    def __repr__(self): return '<WithdrawalServerCompositionLocal redacted>'

    def _operation(self, scope, raw):
        keys, settings = self._keys, self._providers
        if raw['method'] in {'withdrawal_close', 'withdrawal_kakao_close'} and settings is None:
            raise RuntimeError('explicit original provider settings required before closure admission')
        withdrawal = _repository(scope, 'miray_app_account_service', PostgresAppAccountWithdrawalRepository)
        binding = PostgresWithdrawalBindingLocal(accounts=withdrawal.accounts, signing_key=self._key,
            deployment_context=self._context, proof_profile=self._profile)
        preparation = PostgresWithdrawalLookupPreparationLocal(binding, deployment_context=self._context)
        attempts = PostgresWithdrawalOperationAttemptLocal(preparation, deployment_context=self._context)
        nonces = (_repository(scope, 'miray_app_apple_withdrawal_nonce_service', PostgresAppleWithdrawalNonceLocal,
            reference_key=keys._withdrawal) if raw['method'] == 'withdrawal_challenge' or 'nonce' in raw else None)

        def flow(provider, nonce, guard):
            clock = lambda: datetime.now(timezone.utc)
            if provider == 'kakao':
                journal = _repository(scope, 'miray_app_kakao_unlink_journal_service', PostgresKakaoUnlinkJournalLocal,
                    original_lookup=guard)
                def worker():
                    db = scope.get('miray_app_provider_withdrawal_reader')
                    return KakaoWithdrawalUnlinkLocal(db.execute, db.begin, db.commit, db.rollback,
                        verify_request=settings.kakao_verify_request, unlink_request=settings.kakao_unlink_request,
                        expected_app_id=settings.kakao_app_id, reference_key=keys._withdrawal,
                        subject_reference_key=keys._subject, clock=clock, journal=journal)
                return KakaoWithdrawalCloseLocal(withdrawal=withdrawal, verify_request=settings.kakao_verify_request,
                    expected_app_id=settings.kakao_app_id, worker_factory=worker, reference_key=keys._withdrawal,
                    subject_reference_key=keys._subject, clock=clock)
            if provider not in {'apple', 'google'}: raise RuntimeError('original provider unavailable')
            journal = _repository(scope, 'miray_app_provider_revoke_journal_service', PostgresProviderRevokeJournalLocal)
            verifier = (AppleIdTokenVerifier(audience=settings.apple_client_id, expected_nonce=nonce,
                jwks_loader=settings.apple_jwks_loader, clock=lambda: clock().timestamp()) if provider == 'apple'
                else GoogleIdTokenVerifier(audience=settings.google_client_id, request=settings.google_certificate_request))
            normalizer = ProviderIdentityNormalizer(provider, verify_credential=verifier,
                reference_key=keys._subject, clock=clock)
            def worker(claim):
                db = scope.get('miray_app_provider_withdrawal_reader')
                common = dict(request=settings.oauth_request, reference_key=keys._withdrawal,
                    subject_reference_key=keys._subject, clock=clock, journal=journal)
                if provider == 'apple':
                    return AppleWithdrawalRevokeLocal(db.execute, db.begin, db.commit, db.rollback, **common,
                        client_id=settings.apple_client_id, team_id=settings.apple_team_id, key_id=settings.apple_key_id,
                        signing_key=settings.apple_signing_key, expected_nonce=nonce,
                        jwks_loader=settings.apple_jwks_loader, challenge_claim=claim)
                return GoogleWithdrawalRevokeLocal(db.execute, db.begin, db.commit, db.rollback, **common,
                    client_id=settings.google_client_id, client_secret=settings.google_client_secret,
                    certificate_request=settings.google_certificate_request)
            return ProviderWithdrawalCloseLocal(withdrawal=withdrawal, normalizer=normalizer, worker_factory=worker,
                reference_key=keys._withdrawal, subject_reference_key=keys._subject,
                nonce_repository=nonces if provider == 'apple' else None, clock=clock)

        return WithdrawalOperationRequestsLocal(attempts, flow_factory=flow, reference_key=keys._withdrawal,
            nonces=nonces, deployment_context=self._context,session_withdrawal=withdrawal)

    def _status(self, scope, bearer, raw):
        # This selector reads metadata only. The chosen original reader still
        # performs its complete schema/audit/subject/dispatch/expiry proof.
        db = scope.get('miray_app_withdrawal_status_reader')
        tx = db.begin()
        try:
            db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY', transaction_id=tx)
            rows = _returned_rows(db.execute('''SELECT provider FROM service.app_withdrawal_status_lookup
                WHERE lookup_ref=:lookup_ref AND operation_ref=CAST(:operation_ref AS uuid)
                  AND issued_at<=clock_timestamp() AND expires_at>clock_timestamp()''',
                _lookup(bearer, raw['operation_ref']), transaction_id=tx, formatted=True))
            if len(rows) != 1 or set(rows[0]) != {'provider'} or rows[0]['provider'] not in {'apple', 'google', 'kakao'}:
                raise RuntimeError('original lookup provider unconfirmed')
            provider = rows[0]['provider']
            db.commit(tx)
        except Exception:
            try: db.rollback(tx)
            except Exception: pass
            raise RuntimeError('original status selection unconfirmed') from None
        kakao = provider == 'kakao'
        cls = PostgresKakaoWithdrawalStatusLookupLocal if kakao else PostgresWithdrawalStatusLookupLocal
        role = 'miray_app_kakao_withdrawal_status_reader' if kakao else 'miray_app_withdrawal_status_reader'
        status = KakaoWithdrawalStatusHTTPLocal if kakao else WithdrawalStatusHTTPLocal
        return status(signing_key=self._key,
            reader_factory=lambda: _repository(scope, role, cls, deployment_context=self._context),
            deployment_context=self._context, proof_profile=self._profile)

    def dispatch(self, *, http_method, path, headers, body):
        try:
            server_composition_policy(); self._keys.check()
            # Parse before any SDK/DB construction. Only this request's lexical
            # scope is captured; concurrent invocations share no authority slot.
            parser = WithdrawalRouteAssemblyLocal(operation_factory=lambda: None, status_factory=lambda: None,
                public_key_x963=self._public, expected_key_sha256=self._profile._pins[0],
                deployment_context=self._context, request_origin_binding=self._db._binding, proof_profile=self._profile)
            try: bearer, raw = parser._request(http_method, path, headers, body)
            except Exception: return WithdrawalRouteResponseLocal(400, b'{"code":"WITHDRAWAL_REQUEST_INVALID"}')
            if self._context!='synthetic_test':self._context.require_request_admission()
            if self._context!='synthetic_test' and self._providers is not None:
                self._providers.check(self._context)
            # A signed record read does not need provider OAuth credentials.
            # Missing closure dependencies must hold before opening any DB
            # scope or consuming the durable one-use close reservation.
            if raw['method'] in {'withdrawal_close', 'withdrawal_kakao_close'} and self._providers is None:
                return WithdrawalRouteResponseLocal(503, b'{"code":"WITHDRAWAL_RESPONSE_UNCONFIRMED"}')
            with self._db.request() as scope:
                router = WithdrawalRouteAssemblyLocal(operation_factory=lambda: self._operation(scope, raw),
                    status_factory=lambda: self._status(scope, bearer, raw), public_key_x963=self._public,
                    expected_key_sha256=self._profile._pins[0], deployment_context=self._context,
                    request_origin_binding=self._db._binding, proof_profile=self._profile)
                response = router.dispatch(http_method=http_method, path=path, headers=headers, body=body)
            return response
        except Exception:
            diagnostic_failure()
            return WithdrawalRouteResponseLocal(503, b'{"code":"WITHDRAWAL_RESPONSE_UNCONFIRMED"}')
