"""Undeployed, TEST-only Lambda entry point for reviewed app-auth routes.

The deployed M01 Lambda is untouched. This handler makes no AWS call while the
independent test gate or checked-in provider flag is closed. Activation still
requires separate IAM, database-role secrets, SES and route review.
"""

from __future__ import annotations

import base64
import binascii
import json
import os
import time
from collections.abc import Callable, Mapping
from contextlib import contextmanager
from typing import Any
from urllib.parse import urlsplit

from skin_engine.config_loader import load
from skin_engine.miray_skin_state_kms import build_kms_skin_state_encryptor
from tools.p3_a05_app_auth_data_api import AppAuthDataApi
from tools.p3_a05_app_auth_runtime import _response, compose_routes, dispatch
from tools.p3_a05_test_sdk_transport import rds_transport_config


REGION = "ap-northeast-2"
_REQUIRED_ENV = (
    "DATABASE_ARN", "DATABASE_OWNER_SECRET_ARN", "DATABASE_NAME",
    "APP_AUTH_ACCOUNT_SECRET_ARN", "APP_AUTH_ISSUE_GATE_SECRET_ARN",
    "APP_AUTH_KEYS_SECRET_ARN", "APP_AUTH_OTP_FROM_EMAIL",
)

_BOOT_STAGES = frozenset({
    "secret_read", "key_validation", "rds_client", "account_role", "issue_role",
    "quota_role", "skin_state_client", "sender", "route_composition",
})
_BOOT_ERROR_CLASSES = frozenset({
    "ClientError", "EndpointConnectionError", "ConnectTimeoutError", "ReadTimeoutError",
    "ValueError", "KeyError", "TypeError", "RuntimeError", "JSONDecodeError",
})
_BOOT_ERROR_CODES = frozenset({
    "AccessDeniedException", "InvalidSecretException", "DatabaseResumingException",
    "DatabaseUnavailableException", "StatementTimeoutException", "ServiceUnavailableError",
    "ThrottlingException", "ResourceNotFoundException", "BadRequestException",
    "InternalServerErrorException", "InvalidRequestException", "ForbiddenException",
})


def _boot_event(stage: str, phase: str, elapsed_ms: int, error: Exception | None = None) -> None:
    """Static TEST bootstrap stages only; never stringify exceptions or AWS responses."""
    try:
        if stage not in _BOOT_STAGES or phase not in {"start", "pass", "error"}:
            return
        error_class, error_code = "none", "none"
        if error is not None:
            name = type(error).__name__
            error_class = name if name in _BOOT_ERROR_CLASSES else "OTHER"
            response = getattr(error, "response", None)
            detail = response.get("Error") if type(response) is dict else None
            code = detail.get("Code") if type(detail) is dict else None
            error_code = code if type(code) is str and code in _BOOT_ERROR_CODES else "OTHER"
        print("P3_A05_AUTH_BOOT_V1 " + json.dumps({
            "stage": stage, "phase": phase, "elapsed_ms": min(60000, max(0, elapsed_ms)),
            "error_class": error_class, "error_code": error_code,
        }, separators=(",", ":")), flush=True)
    except Exception:
        # Diagnostic output cannot change authentication or publish error details.
        pass


@contextmanager
def _bootstrap_step(stage: str):
    started = time.monotonic_ns()
    _boot_event(stage, "start", 0)
    try:
        yield
    except Exception as error:
        _boot_event(stage, "error", (time.monotonic_ns() - started) // 1_000_000, error)
        raise
    else:
        _boot_event(stage, "pass", (time.monotonic_ns() - started) // 1_000_000)


def _gate_closed(environment: Mapping[str, str]) -> bool:
    return (
        environment.get("SKINANALYSIS_ENVIRONMENT") != "test"
        or environment.get("AWS_REGION") != REGION
        or environment.get("PUBLIC_PILOT_ENABLED") != "false"
        or environment.get("APP_INTAKE_OPEN") != "false"
        or environment.get("APP_PURCHASE_OPEN") != "false"
        or environment.get("LOG_PAYLOADS_ALLOWED") != "false"
        or environment.get("APP_AUTH_TEST_ENABLED") != "true"
        or bool(environment.get("NICEPAY_SECRET_ARN"))
        or load("app_login_plan").get("provider_connections_enabled") is not True
    )


def _required(environment: Mapping[str, str], name: str) -> str:
    value = environment.get(name)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"missing auth runtime setting: {name}")
    return value


def _keys(secret: object) -> tuple[bytes, bytes, bytes, str]:
    if not isinstance(secret, dict) or secret.get("configured") is not True:
        raise ValueError("auth keys are not configured")
    keys = []
    for name in ("rate_hmac_b64", "subject_hmac_b64", "email_hmac_b64"):
        encoded = secret.get(name)
        if not isinstance(encoded, str) or not encoded:
            raise ValueError("auth key missing")
        try:
            key = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise ValueError("auth key encoding invalid") from exc
        if len(key) < 32:
            raise ValueError("auth key too short")
        keys.append(key)
    if len(set(keys)) != 3:
        raise ValueError("auth keys must be distinct")
    naver_secret = secret.get("naver_client_secret")
    if not isinstance(naver_secret, str) or not naver_secret:
        raise ValueError("Naver runtime secret missing")
    return keys[0], keys[1], keys[2], naver_secret


def _sender(client: Any, source: str) -> Callable[[str, str], None]:
    origin = load("app_public_disclosure")["first_party_origin"]
    domain = urlsplit(origin).hostname
    if not domain or not source.endswith("@" + domain) or source.count("@") != 1:
        raise ValueError("OTP sender must use the published first-party domain")

    def send_code(recipient: str, code: str) -> None:
        if not isinstance(code, str) or len(code) != 6 or not code.isascii() or not code.isdecimal():
            raise ValueError("invalid OTP code")
        client.send_email(
            Source=source,
            Destination={"ToAddresses": [recipient]},
            Message={
                "Subject": {"Data": "뽀피 로그인 인증번호", "Charset": "UTF-8"},
                "Body": {"Text": {
                    "Data": f"뽀피 로그인 인증번호는 {code}입니다. 5분 안에 입력해 주세요.",
                    "Charset": "UTF-8",
                }},
            },
        )

    return send_code


def _attest_role(db: AppAuthDataApi, expected: str) -> None:
    result = db.execute(
        """SELECT current_user AS role, rolsuper, rolcreaterole, rolcreatedb,
                  rolbypassrls, rolinherit, rolcanlogin
           FROM pg_roles WHERE rolname=current_user""",
        formatted=True,
    )
    try:
        rows = json.loads(result["formattedRecords"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("auth database role attestation unavailable") from exc
    if len(rows) != 1 or rows[0] != {
        "role": expected,
        "rolsuper": False,
        "rolcreaterole": False,
        "rolcreatedb": False,
        "rolbypassrls": False,
        "rolinherit": False,
        "rolcanlogin": True,
    }:
        raise ValueError("unexpected auth database role")


def build_routes(environment: Mapping[str, str], client_factory: Callable[[str], Any], *,
                 apple_login_token_context=None, apple_login_token_key_arn=None,
                 google_login_token_context=None,google_login_token_key_arn=None,
                 kakao_login_target_context=None,kakao_login_target_key_arn=None,
                 account_withdrawal_context=None):
    """Build only after all closed-gate checks, without using owner DB credentials."""
    if _gate_closed(environment):
        raise ValueError("TEST auth gate is closed")
    settings = {name: _required(environment, name) for name in _REQUIRED_ENV}
    if settings["DATABASE_NAME"] != "skinanalysis":
        raise ValueError("unexpected auth database")
    secret_refs = (
        settings["DATABASE_OWNER_SECRET_ARN"],
        settings["APP_AUTH_ACCOUNT_SECRET_ARN"],
        settings["APP_AUTH_ISSUE_GATE_SECRET_ARN"],
        settings["APP_AUTH_KEYS_SECRET_ARN"],
    )
    quota_enabled = environment.get("APP_QUOTA_STATUS_TEST_ENABLED") == "true"
    if quota_enabled:
        settings["APP_QUOTA_STATUS_SECRET_ARN"] = _required(environment, "APP_QUOTA_STATUS_SECRET_ARN")
        secret_refs += (settings["APP_QUOTA_STATUS_SECRET_ARN"],)
    if len(set(secret_refs)) != len(secret_refs):
        raise ValueError("auth secrets must have distinct references")
    key_request=dict(SecretId=settings['APP_AUTH_KEYS_SECRET_ARN'])
    if (kakao_login_target_context is None)!=(kakao_login_target_key_arn is None):
        raise ValueError('paired sealed Kakao login source/key required')
    if kakao_login_target_context is not None:
        from skin_engine.app_kakao_source_context import kakao_source_context
        from skin_engine.app_kakao_admin_material_local import prepared_binding
        from skin_engine.app_withdrawal_server_bootstrap_local import _actual_policy
        from skin_engine.app_apple_login_token_local import _policy as token_policy
        kakao_source_context(kakao_login_target_context);prepared_binding()
        ref=_actual_policy()['secret_references']['original_login']
        if (settings['APP_AUTH_KEYS_SECRET_ARN']!=ref['arn']
                or kakao_login_target_key_arn!=token_policy()['kms_transport']['reviewed_key_arn']):
            raise ValueError('same pinned original Kakao auth keys required')
        key_request.update(VersionId=ref['version_id'],VersionStage='AWSCURRENT')
    closure_context=account_withdrawal_context if account_withdrawal_context is not None else apple_login_token_context
    if account_withdrawal_context is not None:
        from skin_engine.app_apple_login_token_local import require_token_context
        if (require_token_context(account_withdrawal_context) is None
                or environment.get('APP_ACCOUNT_WITHDRAWAL_TEST_ENABLED')!='true'
                or any(value is not None and value is not account_withdrawal_context for value in
                    (apple_login_token_context,google_login_token_context,kakao_login_target_context))):
            raise ValueError('same sealed committed account closure context required')
    if google_login_token_context is not None:
        from skin_engine.app_google_login_token_local import google_source_context
        from skin_engine.app_withdrawal_server_bootstrap_local import _actual_policy
        google_source_context(google_login_token_context)
        if settings['APP_AUTH_KEYS_SECRET_ARN']!=_actual_policy()['secret_references']['original_login']['arn']:
            raise ValueError('same pinned original Google auth keys reference required')
    with _bootstrap_step("secret_read"):
        key_response = client_factory("secretsmanager").get_secret_value(**key_request)
        raw = key_response.get("SecretString")
    with _bootstrap_step("key_validation"):
        if not isinstance(raw, str) or len(raw) > 16384:
            raise ValueError("auth key secret unavailable")
        try:
            secret = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError("auth key secret invalid") from exc
        rate_key, subject_key, email_key, naver_secret = _keys(secret)
    with _bootstrap_step("rds_client"):
        rds = client_factory("rds-data")
    common = dict(
        cluster_arn=settings["DATABASE_ARN"],
        owner_secret_arn=settings["DATABASE_OWNER_SECRET_ARN"],
        database=settings["DATABASE_NAME"],
    )
    account_db = AppAuthDataApi(
        rds, auth_secret_arn=settings["APP_AUTH_ACCOUNT_SECRET_ARN"], **common,
    )
    issue_db = AppAuthDataApi(
        rds, auth_secret_arn=settings["APP_AUTH_ISSUE_GATE_SECRET_ARN"], **common,
    )
    with _bootstrap_step("account_role"):
        _attest_role(account_db, "miray_app_account_service")
    with _bootstrap_step("issue_role"):
        _attest_role(issue_db, "miray_app_auth_issue_gate")
    quota_db = None
    if quota_enabled:
        quota_db = AppAuthDataApi(
            rds, auth_secret_arn=settings["APP_QUOTA_STATUS_SECRET_ARN"], **common,
        )
        with _bootstrap_step("quota_role"):
            _attest_role(quota_db, "miray_app_quota_status_service")
    skin_state_enabled = environment.get("APP_SKIN_STATE_TEST_ENABLED") == "true"
    skin_state_encrypt = None
    if skin_state_enabled:
        with _bootstrap_step("skin_state_client"):
            skin_state_encrypt = build_kms_skin_state_encryptor(
                environ=environment,
                client_factory=lambda service, **_kwargs: client_factory(service),
            )
    with _bootstrap_step("sender"):
        sender = _sender(client_factory("ses"), settings["APP_AUTH_OTP_FROM_EMAIL"])
    token_factory = None
    if apple_login_token_context is not None:
        from skin_engine.app_apple_login_token_bootstrap import OriginalAppleLoginTokenBootstrap
        token_factory = OriginalAppleLoginTokenBootstrap(context=apple_login_token_context,
            sdk_client_factory=client_factory, key_arn=apple_login_token_key_arn, subject_key=subject_key)
    elif apple_login_token_key_arn is not None:
        raise ValueError('sealed TEST provider context required for original Apple capture')
    google_factory = None
    if google_login_token_context is not None:
        from skin_engine.app_google_login_token_bootstrap import OriginalGoogleLoginTokenBootstrap
        google_factory = OriginalGoogleLoginTokenBootstrap(context=google_login_token_context,
            sdk_client_factory=client_factory,key_arn=google_login_token_key_arn,
            subject_key=subject_key,original_login_response=key_response)
    elif google_login_token_key_arn is not None:
        raise ValueError('sealed Google TEST context required')
    kakao_factory=None
    if kakao_login_target_context is not None:
        from skin_engine.app_kakao_login_bootstrap import OriginalKakaoLoginBootstrap
        kakao_factory=OriginalKakaoLoginBootstrap(context=kakao_login_target_context,sdk_client_factory=client_factory,
            key_arn=kakao_login_target_key_arn,subject_key=subject_key,original_login_response=key_response)
    withdrawal_committed = None
    if closure_context is not None and environment.get("APP_ACCOUNT_WITHDRAWAL_TEST_ENABLED") == "true":
        def withdrawal_committed():
            from skin_engine.app_stored_apple_token_enqueue_local import enqueue
            return enqueue(context=closure_context,sdk_factory=client_factory,
                method='account_withdrawal',status_code=202,close_client=False)
    with _bootstrap_step("route_composition"):
        return compose_routes(
        account_db, issue_gate_db=issue_db,
        rate_key=rate_key, subject_key=subject_key, email_key=email_key,
        naver_client_secret=naver_secret,
        send_email_code=sender,
        portfolio_test_enabled=environment.get("APP_PORTFOLIO_TEST_ENABLED") == "true",
        saved_candidates_test_enabled=environment.get("APP_SAVED_CANDIDATES_TEST_ENABLED") == "true",
        skin_state_test_enabled=skin_state_enabled,
        skin_state_encrypt=skin_state_encrypt,
        history_consent_test_enabled=environment.get("APP_HISTORY_CONSENT_TEST_ENABLED") == "true",
        history_environment=environment,
        quota_status_test_enabled=quota_enabled,
        quota_read_db=quota_db,
        account_withdrawal_test_enabled=environment.get("APP_ACCOUNT_WITHDRAWAL_TEST_ENABLED") == "true",
        apple_login_token_capture_factory=token_factory,
        google_login_token_capture_factory=google_factory,
        kakao_login_target_capture_factory=kakao_factory,
        account_withdrawal_committed=withdrawal_committed,
    )


def _committed_account_withdrawal_response(event, result):
    """Only a complete server-owned closure acceptance survives SDK cleanup."""
    try:
        from skin_engine.app_auth_json import parse_auth_json
        p=load('app_account_withdrawal');route=p['http']
        http=event['requestContext']['http']
        body=parse_auth_json(result['body'])
        return (event['rawPath']==route['path'] and http['method']==route['method']
            and type(result['statusCode'])is int and result['statusCode']==202
            and type(body)is dict and set(body)==set(p['response_fields'])
            and body['schema_version']==p['version'] and body['account_closed']is True
            and type(body['history_deletion_scheduled'])is bool and body['deletion_completed']is False)
    except Exception:return False


def handler(event: object, _context: Any, *, apple_login_token_context=None,
            apple_login_token_key_arn=None,google_login_token_context=None,
            google_login_token_key_arn=None,kakao_login_target_context=None,
            kakao_login_target_key_arn=None,account_withdrawal_context=None) -> dict[str, Any]:
    from skin_engine.app_current_request_pause_review import runtime_environment
    clients: list[Any] = []
    cleanup_failed = False
    try:
        environment = runtime_environment(os.environ)
        if _gate_closed(environment):
            return _response(503, "auth_runtime_disabled")
        from skin_engine.app_current_request_pause_review import request_pause_decision
        paused = request_pause_decision(event, environment)
        if paused is not None:
            return _response(paused.status, paused.code)
        import boto3

        def client_factory(service: str, *, region_name=REGION, config=None) -> Any:
            if region_name != REGION:
                raise ValueError('fixed TEST SDK region required')
            options = {"config": rds_transport_config()} if service == "rds-data" else (
                {"config": config} if config is not None else {})
            client = boto3.client(service, region_name=REGION, **options)
            if not any(client is current for current in clients):
                clients.append(client)
            return client

        try:
            capture_options = {} if apple_login_token_context is None and apple_login_token_key_arn is None else dict(
                apple_login_token_context=apple_login_token_context,
                apple_login_token_key_arn=apple_login_token_key_arn)
            if google_login_token_context is not None or google_login_token_key_arn is not None:
                capture_options.update(google_login_token_context=google_login_token_context,
                    google_login_token_key_arn=google_login_token_key_arn)
            if kakao_login_target_context is not None or kakao_login_target_key_arn is not None:
                capture_options.update(kakao_login_target_context=kakao_login_target_context,
                    kakao_login_target_key_arn=kakao_login_target_key_arn)
            if account_withdrawal_context is not None:capture_options['account_withdrawal_context']=account_withdrawal_context
            routes = build_routes(environment, client_factory, **capture_options)
        except Exception as error:
            # Only bootstrap reads have run. No route/provider/write was dispatched.
            response = getattr(error, "response", {})
            detail = response.get("Error", {}) if isinstance(response, dict) else {}
            if isinstance(detail, dict) and detail.get("Code") == "DatabaseResumingException":
                result = _response(503, "auth_database_resuming")
                resume = load('app_login_plan')['client_database_resume_retry']
                # Native JSON transports may discard duplicate object members.
                # This response header independently attests no route ran.
                result['headers'][resume['not_started_header']] = resume['not_started_header_value']
            else:
                raise
        else:
            result = dispatch(event, routes=routes, environment=environment)
    except Exception:
        # No request body, provider credential, address, key, or AWS error in logs.
        result = _response(503, "auth_runtime_unavailable")
    finally:
        for client in reversed(clients):
            try:
                client.close()
            except Exception:
                cleanup_failed = True
    if cleanup_failed:
        if not _committed_account_withdrawal_response(event,result):
            return _response(503,"auth_runtime_unavailable")
        # Fixed labels only. A pool-close failure cannot revoke a COMMIT ACK
        # and induce another destructive request after known account closure.
        print(json.dumps({'kind':'APP_AUTH_CLEANUP_FAILURE','account_closure_acknowledged':True}))
    return result
