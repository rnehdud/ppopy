"""Local composition of the future dedicated app-auth Lambda.

The entry point is closed by default. It requires an explicit TEST-only gate,
separate Data API credentials, server keys and an explicit OTP sender before any
auth route can be invoked. This module is not part of the deployed M01 Lambda.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from typing import Any

from skin_engine.app_account_access import AccountAccessService
from skin_engine.app_account_postgres import PostgresAccountRepository
from skin_engine.app_account_session import AccountSessionService
from skin_engine.app_account_withdrawal import PostgresAppAccountWithdrawalRepository
from skin_engine.app_account_withdrawal_route import AppAccountWithdrawalRoute
from skin_engine.app_authenticated_freemium import AuthenticatedFreemiumService
from skin_engine.app_freemium_postgres import PostgresFreemiumQuotaRepository
from skin_engine.app_quota_status_route import AppQuotaStatusRoute
from skin_engine.app_apple_identity import AppleIdTokenVerifier
from skin_engine.app_apple_login_route import AppAppleChallengeRoute, AppAppleLoginRoute
from skin_engine.app_apple_nonce import PostgresAppleLoginNonce
from skin_engine.app_email_login_route import AppEmailOtpIssueRoute, AppEmailOtpVerifyRoute
from skin_engine.app_email_otp import PostgresEmailOtpChallenges, verified_email_subject
from skin_engine.app_google_identity import GoogleIdTokenVerifier
from skin_engine.app_google_login_route import AppGoogleLoginRoute
from skin_engine.app_kakao_identity import KakaoAccessTokenVerifier
from skin_engine.app_kakao_login_route import AppKakaoLoginRoute
from skin_engine.app_naver_identity import NaverAccessTokenVerifier
from skin_engine.app_naver_login_route import AppNaverLoginRoute
from skin_engine.app_protection_issue_limit import PostgresAppProtectionIssueGate
from skin_engine.app_protection_session import PostgresAppProtectionSessionIssuer
from skin_engine.app_protection_session_route import AppProtectionSessionRoute
from skin_engine.app_provider_identity import ProviderIdentityNormalizer
from skin_engine.app_server_verifiers import PostgresBearerSessionRevoker, PostgresBearerSessionVerifier, PostgresSensitiveConsentVerifier
from skin_engine.app_session_route import AppSessionLogoutRoute, AppSessionRestoreRoute
from skin_engine.app_routine_portfolio import PostgresRoutinePortfolioRepository
from skin_engine.app_routine_portfolio_route import AppRoutinePortfolioRoute
from skin_engine.app_saved_candidates import PostgresSavedCandidatesRepository
from skin_engine.app_saved_candidates_route import AppSavedCandidatesRoute
from skin_engine.app_history_consent_route import AppHistoryConsentTestRoute
from skin_engine.app_history_notice import history_consent_test_enabled, history_notice_test_enabled
from skin_engine.app_history_postgres import PostgresAppHistoryLifecycle
from skin_engine.config_loader import load
from skin_engine.miray_skin_state import PostgresSkinStateRepository
from skin_engine.miray_skin_state_route import MiraySkinStateRoute
from tools.p3_a05_app_auth_data_api import AppAuthDataApi


def _response(status: int, code: str) -> dict[str, Any]:
    return {
        "statusCode": status,
        "headers": {"Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store"},
        "body": json.dumps({"code": code}, separators=(",", ":")),
        "isBase64Encoded": False,
    }


def compose_routes(
    db: Any, *, issue_gate_db: Any, rate_key: bytes, subject_key: bytes, email_key: bytes,
    naver_client_secret: str, send_email_code: Callable[[str, str], None],
    portfolio_test_enabled: bool = False,
    saved_candidates_test_enabled: bool = False,
    skin_state_test_enabled: bool = False,
    skin_state_encrypt: Callable[[bytes], tuple[bytes, str]] | None = None,
    history_consent_test_enabled: bool = False,
    history_environment: Mapping[str, str] | None = None,
    quota_status_test_enabled: bool = False,
    quota_read_db: Any = None,
    account_withdrawal_test_enabled: bool = False,
    apple_login_token_capture_factory: Callable | None = None,
    google_login_token_capture_factory: Callable | None = None,
    kakao_login_target_capture_factory: Callable | None = None,
    account_withdrawal_committed: Callable[[], object] | None = None,
) -> dict[tuple[str, str], Any]:
    """Connect reviewed route classes to a dedicated auth database binding."""
    if not all(isinstance(key, bytes) and len(key) >= 32 for key in (
        rate_key, subject_key, email_key,
    )):
        raise ValueError("three independent server keys are required")
    if len({rate_key, subject_key, email_key}) != 3:
        raise ValueError("server keys must be distinct")
    if not callable(send_email_code):
        raise ValueError("OTP sender binding required")
    if type(db) is not AppAuthDataApi or type(issue_gate_db) is not AppAuthDataApi:
        raise ValueError("two dedicated auth database adapters required")
    if db.secret_arn == issue_gate_db.secret_arn:
        raise ValueError("account and issue-gate database credentials must be distinct")
    if quota_status_test_enabled is True:
        if type(quota_read_db) is not AppAuthDataApi:
            raise ValueError("dedicated quota read adapter required")
        if quota_read_db.secret_arn in (db.secret_arn, issue_gate_db.secret_arn):
            raise ValueError("quota read credential must be distinct")
        auth_binding, quota_binding = db._binding(), quota_read_db._binding()
        if any(auth_binding[key] != quota_binding[key] for key in ("resourceArn", "database")):
            raise ValueError("quota display must use the same account database")

    verifier = PostgresBearerSessionVerifier(db.execute)
    repository = PostgresAccountRepository(db.execute, db.begin, db.commit, db.rollback)
    access = AccountAccessService(repository)
    sensitive_consent = PostgresSensitiveConsentVerifier(repository)
    accounts = AccountSessionService(repository)
    issue_gate = PostgresAppProtectionIssueGate(
        issue_gate_db.execute, issue_gate_db.begin, issue_gate_db.commit,
        issue_gate_db.rollback, hmac_key=rate_key,
    )
    protection = AppProtectionSessionRoute(
        issuer=PostgresAppProtectionSessionIssuer(
            db.execute, db.begin, db.commit, db.rollback,
        ), rate_gate=issue_gate,
    )
    apple_nonce = PostgresAppleLoginNonce(db.execute)
    email_challenges = PostgresEmailOtpChallenges(
        db.execute, db.begin, db.commit, db.rollback,
        hmac_key=email_key, send_code=send_email_code,
    )
    identity = lambda provider, check: ProviderIdentityNormalizer(
        provider, verify_credential=check, reference_key=subject_key,
    )
    plan = load("app_login_plan")
    token_capture = None
    apple_identity_factory = lambda nonce: identity(
        "apple", AppleIdTokenVerifier.from_config(expected_nonce=nonce,
            jwks_loader=token_capture.apple_keys_loader if token_capture is not None else None),
    )
    if apple_login_token_capture_factory is not None:
        from skin_engine.app_apple_login_token_local import AppleLoginTokenCaptureLocal
        if not callable(apple_login_token_capture_factory):
            raise ValueError("trusted original-login token factory required")
        token_capture = apple_login_token_capture_factory(db, apple_identity_factory)
        if (type(token_capture) is not AppleLoginTokenCaptureLocal
                or token_capture.client_id != plan["apple_login"]["server_client_id"]
                or token_capture.normalizer_factory is not apple_identity_factory
                or any(getattr(token_capture,k) != getattr(db,k) for k in ('execute','begin','commit','rollback'))):
            raise ValueError("original-login token factory must preserve auth DB, identity and client binding")
    if google_login_token_capture_factory is not None:
        from skin_engine.app_google_login_token_bootstrap import OriginalGoogleLoginTokenBootstrap
        if type(google_login_token_capture_factory) is not OriginalGoogleLoginTokenBootstrap:
            raise ValueError("trusted original Google factory required")
    google_identity = identity("google", GoogleIdTokenVerifier.from_config(
        request=google_login_token_capture_factory.google_certificates if google_login_token_capture_factory is not None else None))
    google_capture = google_owner = None
    if google_login_token_capture_factory is not None:
        google_capture, google_owner = google_login_token_capture_factory(db, google_identity)
        if (google_capture.normalizer is not google_identity
                or google_capture.client_id != plan['google_login']['server_oauth_client_id']
                or google_capture._context is not google_owner._context
                or any(getattr(google_capture,k) != getattr(db,k) for k in ('execute','begin','commit','rollback'))):
            raise ValueError("same original Google DB, client, context and identity required")
    if kakao_login_target_capture_factory is not None:
        from skin_engine.app_kakao_login_bootstrap import OriginalKakaoLoginBootstrap
        if type(kakao_login_target_capture_factory) is not OriginalKakaoLoginBootstrap:
            raise ValueError('trusted original Kakao factory required')
    kakao_identity=identity('kakao',KakaoAccessTokenVerifier.from_config(**(
        {'request':kakao_login_target_capture_factory.verification_request} if kakao_login_target_capture_factory is not None else {})))
    kakao_capture=kakao_owner=None
    if kakao_login_target_capture_factory is not None:
        kakao_capture,kakao_owner=kakao_login_target_capture_factory(db,kakao_identity)
        if (kakao_capture._source_db is not db or kakao_capture.verifier is not kakao_identity._verify_credential
                or kakao_capture._context is not kakao_owner._context):
            raise ValueError('same original Kakao source/context/verifier required')
    routes = {
        ("POST", plan["protection_session"]["path"]): protection,
        ("POST", plan["google_login"]["path"]): AppGoogleLoginRoute(
            session_verifier=verifier,
            google_identity=google_identity,
            accounts=accounts,token_capture=google_capture,sdk_owner_signer=google_owner,
        ),
        ("POST", plan["apple_login"]["challenge_path"]): AppAppleChallengeRoute(
            session_verifier=verifier, challenges=apple_nonce,
        ),
        ("POST", plan["apple_login"]["path"]): AppAppleLoginRoute(
            session_verifier=verifier, challenges=apple_nonce,
            apple_identity_factory=apple_identity_factory, accounts=accounts,
            token_capture=token_capture,
        ),
        ("POST", plan["kakao_login"]["path"]): AppKakaoLoginRoute(
            session_verifier=verifier,
            kakao_identity=kakao_identity,
            accounts=accounts,token_capture=kakao_capture,sdk_owner_signer=kakao_owner,
        ),
        ("POST", plan["naver_login"]["path"]): AppNaverLoginRoute(
            session_verifier=verifier,
            naver_identity=identity("naver", NaverAccessTokenVerifier.from_config(
                client_secret=naver_client_secret,
            )), accounts=accounts,
        ),
        ("POST", plan["email_login"]["issue_path"]): AppEmailOtpIssueRoute(
            session_verifier=verifier, challenges=email_challenges,
        ),
        ("POST", plan["email_login"]["verify_path"]): AppEmailOtpVerifyRoute(
            session_verifier=verifier, challenges=email_challenges,
            email_identity=identity("email_otp", verified_email_subject), accounts=accounts,
        ),
        ("GET", plan["session_restore"]["path"]): AppSessionRestoreRoute(
            verify_session=verifier.verify_for_member_login,
            access=access,
            verify_sensitive_consent=sensitive_consent.verify,
        ),
        ("DELETE", plan["session_logout"]["path"]): AppSessionLogoutRoute(
            revoker=PostgresBearerSessionRevoker(db.execute),
        ),
    }
    if len(routes) != 10:
        raise RuntimeError("auth route map is incomplete")
    if portfolio_test_enabled is True:
        portfolio = AppRoutinePortfolioRoute(
            verify_session=verifier.verify_for_member_access,
            repository=PostgresRoutinePortfolioRepository(
                db.execute, db.begin, db.commit, db.rollback,
                accounts=repository, access=access,
            ),
        )
        path = load("miray_navigation")["portfolio_http"]["path"]
        routes.update({(method, path): portfolio for method in ("GET", "PUT")})
    if saved_candidates_test_enabled is True:
        saved_candidates = AppSavedCandidatesRoute(
            verify_session=verifier.verify_for_member_access,
            repository=PostgresSavedCandidatesRepository(
                db.execute, db.begin, db.commit, db.rollback,
                accounts=repository, access=access,
            ),
        )
        path = load("miray_navigation")["saved_candidates_http"]["path"]
        routes.update({(method, path): saved_candidates for method in ("GET", "PUT")})
    if skin_state_test_enabled is True:
        if not callable(skin_state_encrypt):
            raise ValueError("skin-state encryptor required")
        skin_state = MiraySkinStateRoute(
            verify_session=verifier.verify_for_member_login,
            verify_sensitive_consent=sensitive_consent.verify,
            repository=PostgresSkinStateRepository(
                db.execute, db.begin, db.commit, db.rollback,
                accounts=repository, access=access, encrypt=skin_state_encrypt,
                history_notice_version=load("app_history_consent")["notice"]["version"],
                history_storage_authorized=lambda: history_notice_test_enabled(history_environment or {}),
            ),
        )
        route = load("miray_skin_state")["http"]
        routes[(route["method"], route["path"])] = skin_state
    if history_consent_test_enabled is True:
        if history_environment is None:
            raise ValueError("trusted TEST history environment required")
        config = load("app_history_consent")
        history = AppHistoryConsentTestRoute(
            deployment_context="aws_test", environment=history_environment,
            # A valid bound account can withdraw without renewing processing
            # consent or updated signup notices. Grant rechecks them under lock.
            verify_session=verifier.verify,
            verify_sensitive_consent=sensitive_consent.verify,
            lifecycle=PostgresAppHistoryLifecycle(
                db.execute, db.begin, db.commit, db.rollback,
                accounts=repository, history_notice_version=config["notice"]["version"],
            ),
        )
        route = config["http"]
        routes.update({(method, route["path"]): history
                       for method in (route["read_method"], route["choice_method"])})
    if quota_status_test_enabled is True:
        route = load("miray_navigation")["quota_status_http"]
        routes[(route["method"], route["path"])] = AppQuotaStatusRoute(
            verify_session=verifier.verify_for_member_access,
            service=AuthenticatedFreemiumService(
                repository, PostgresFreemiumQuotaRepository(
                    quota_read_db.execute, quota_read_db.begin,
                    quota_read_db.commit, quota_read_db.rollback,
                ),
            ),
        )
    if account_withdrawal_test_enabled is True:
        route = load("app_account_withdrawal")["http"]
        routes[(route["method"], route["path"])] = AppAccountWithdrawalRoute(
            # Leaving never requires renewing processing or signup notices.
            verify_session=verifier.verify,
            repository=PostgresAppAccountWithdrawalRepository(
                db.execute, db.begin, db.commit, db.rollback,
            ),
            after_commit=account_withdrawal_committed,
        )
    return routes


def dispatch(
    event: object, *, routes: Mapping[tuple[str, str], Any],
    environment: Mapping[str, str],
) -> dict[str, Any]:
    """Allow only exact reviewed routes behind independent TEST-only controls."""
    if (environment.get("SKINANALYSIS_ENVIRONMENT") != "test"
            or environment.get("PUBLIC_PILOT_ENABLED") != "false"
            or environment.get("APP_INTAKE_OPEN") != "false"
            or environment.get("APP_PURCHASE_OPEN") != "false"
            or environment.get("APP_AUTH_TEST_ENABLED") != "true"
            or load("app_login_plan").get("provider_connections_enabled") is not True):
        return _response(503, "auth_runtime_disabled")
    if not isinstance(event, dict):
        return _response(400, "invalid_request")
    from skin_engine.app_current_request_pause_review import request_pause_decision
    paused = request_pause_decision(event, environment)
    if paused is not None:
        return _response(paused.status, paused.code)
    context = event.get("requestContext")
    http = context.get("http") if isinstance(context, dict) else None
    method = http.get("method") if isinstance(http, dict) else None
    path = event.get("rawPath")
    if not isinstance(method, str) or not isinstance(path, str):
        return _response(400, "invalid_request")
    if path == load("miray_navigation")["portfolio_http"]["path"] and environment.get("APP_PORTFOLIO_TEST_ENABLED") != "true":
        return _response(503, "portfolio_runtime_disabled")
    if (path == load("miray_navigation")["saved_candidates_http"]["path"]
            and environment.get("APP_SAVED_CANDIDATES_TEST_ENABLED") != "true"):
        return _response(503, "saved_candidates_runtime_disabled")
    skin_state = load("miray_skin_state")["http"]
    if path == skin_state["path"] and environment.get("APP_SKIN_STATE_TEST_ENABLED") != "true":
        return _response(503, "skin_state_runtime_disabled")
    if path == load("app_history_consent")["http"]["path"] and not history_consent_test_enabled(environment):
        return _response(503, "history_consent_runtime_disabled")
    if (path == load("miray_navigation")["quota_status_http"]["path"]
            and environment.get("APP_QUOTA_STATUS_TEST_ENABLED") != "true"):
        return _response(503, "quota_status_runtime_disabled")
    if (path == load("app_account_withdrawal")["http"]["path"]
            and environment.get("APP_ACCOUNT_WITHDRAWAL_TEST_ENABLED") != "true"):
        return _response(503, "account_withdrawal_runtime_disabled")
    handler = routes.get((method, path))
    if handler is None:
        return _response(404, "not_found")
    return handler.handle(event)
