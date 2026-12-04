"""AWS Lambda runtime for the P3-A04 TEST-first payment and in-app CS slice.

Only metadata is logged. NICEPAY secrets are fetched from Secrets Manager at
runtime, provider TIDs and CS bodies are KMS-encrypted, and all amount/state
authority remains in PostgreSQL through RDS Data API.
"""

from __future__ import annotations

from base64 import b64decode, b64encode
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import secrets
from typing import Any, Mapping
from urllib.parse import parse_qs, parse_qsl, urlencode, urlsplit, urlunsplit
from uuid import uuid4
import zlib
from contextlib import contextmanager

from skin_engine.consumer_api import ConsumerAPIError, analyze_care_request, search_catalog_products
from skin_engine.persistent_catalog import CatalogRepository
from skin_engine.config_loader import load
from skin_engine.nicepay import (
    AmbiguousProviderResult,
    INITIAL_AMOUNT_KRW,
    INITIAL_PRODUCT_CODE,
    INITIAL_PRODUCT_NAME,
    NicepayClient,
    NicepayCredentials,
    PaymentBoundaryError,
    api_base_for_environment,
    validate_client_key_for_environment,
)


_CLIENTS: dict[str, Any] = {}
_NICEPAY_CLIENT: NicepayClient | None = None
_ASSETS: dict[str, Any] = {}
_ASSET_ROOT = Path(__file__).resolve().parents[1] / "runtime_assets"
_MAX_REQUEST_BYTES = 32_768


def _client(name: str):
    if name not in _CLIENTS:
        import boto3  # Lambda runtime dependency; intentionally lazy for local tests.

        _CLIENTS[name] = boto3.client(name)
    return _CLIENTS[name]


def _required_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"missing runtime configuration: {name}")
    return value


def _asset_json(name: str) -> Any:
    if name not in _ASSETS:
        _ASSETS[name] = json.loads((_ASSET_ROOT / name).read_text(encoding="utf-8"))
    return _ASSETS[name]


def _privacy_config() -> dict[str, Any]:
    value = _asset_json("beta_privacy.json")
    if not isinstance(value, dict):
        raise RuntimeError("invalid privacy runtime asset")
    return value


def _catalog() -> dict[str, Any]:
    value = _asset_json("catalog.json")
    if not isinstance(value, dict) or not isinstance(value.get("products"), list):
        raise RuntimeError("invalid catalog runtime asset")
    return value


@contextmanager
def _catalog_scope():
    backend = os.environ.get("CATALOG_BACKEND", load("persistent_catalog")["default_backend"])
    if backend == "artifact":
        # Explicit operator rollback only; DB errors never take this branch.
        yield _catalog()
    elif backend == "database":
        with CatalogRepository(_execute).runtime_catalog() as catalog:
            yield catalog
    else:
        raise RuntimeError("invalid catalog backend")


def _parameter(name: str, value: Any) -> dict[str, Any]:
    if isinstance(value, bytes):
        encoded = {"blobValue": value}
    elif isinstance(value, bool):
        encoded = {"booleanValue": value}
    elif isinstance(value, int):
        encoded = {"longValue": value}
    else:
        encoded = {"stringValue": str(value)}
    return {"name": name, "value": encoded}


def _execute(
    sql: str,
    parameters: Mapping[str, Any] | None = None,
    *,
    transaction_id: str | None = None,
    formatted: bool = False,
) -> Mapping[str, Any]:
    kwargs: dict[str, Any] = {
        "resourceArn": _required_env("DATABASE_ARN"),
        "secretArn": _required_env("DATABASE_SECRET_ARN"),
        "database": _required_env("DATABASE_NAME"),
        "sql": sql,
        "parameters": [_parameter(k, v) for k, v in (parameters or {}).items()],
    }
    if transaction_id:
        kwargs["transactionId"] = transaction_id
    if formatted:
        kwargs["formatRecordsAs"] = "JSON"
    return _client("rds-data").execute_statement(**kwargs)


def _rows(result: Mapping[str, Any]) -> list[dict[str, Any]]:
    encoded = result.get("formattedRecords")
    if not encoded:
        return []
    value = json.loads(str(encoded))
    return value if isinstance(value, list) else []


def _transaction():
    return _client("rds-data").begin_transaction(
        resourceArn=_required_env("DATABASE_ARN"),
        secretArn=_required_env("DATABASE_SECRET_ARN"),
        database=_required_env("DATABASE_NAME"),
    )["transactionId"]


def _commit(transaction_id: str) -> None:
    _client("rds-data").commit_transaction(
        resourceArn=_required_env("DATABASE_ARN"),
        secretArn=_required_env("DATABASE_SECRET_ARN"),
        transactionId=transaction_id,
    )


def _rollback(transaction_id: str) -> None:
    _client("rds-data").rollback_transaction(
        resourceArn=_required_env("DATABASE_ARN"),
        secretArn=_required_env("DATABASE_SECRET_ARN"),
        transactionId=transaction_id,
    )


def _nicepay_client() -> NicepayClient:
    global _NICEPAY_CLIENT
    if _NICEPAY_CLIENT is not None:
        return _NICEPAY_CLIENT
    raw = _client("secretsmanager").get_secret_value(
        SecretId=_required_env("NICEPAY_SECRET_ARN")
    ).get("SecretString", "")
    try:
        secret = json.loads(raw)
        client_key = secret["NICEPAY_CLIENT_KEY"]
        secret_key = secret["NICEPAY_SECRET_KEY"]
    except (TypeError, KeyError, json.JSONDecodeError) as exc:
        raise RuntimeError("NICEPAY runtime secret is not configured") from exc
    if secret.get("configured") is not True:
        raise RuntimeError("NICEPAY runtime secret is not activated")
    environment = _required_env("SKINANALYSIS_ENVIRONMENT")
    try:
        validate_client_key_for_environment(client_key, environment)
    except ValueError as exc:
        raise RuntimeError("NICEPAY runtime secret does not match the environment") from exc
    _NICEPAY_CLIENT = NicepayClient(
        NicepayCredentials(client_key, secret_key),
        api_base=api_base_for_environment(environment),
    )
    return _NICEPAY_CLIENT


def _encrypt(value: str) -> bytes:
    return _client("kms").encrypt(
        KeyId=_required_env("APPLICATION_DATA_KEY_ARN"),
        Plaintext=value.encode("utf-8"),
        EncryptionContext={"project": "SkinAnalysis", "purpose": "p3-a04"},
    )["CiphertextBlob"]


def _decrypt(value: str) -> str:
    plaintext = _client("kms").decrypt(
        CiphertextBlob=b64decode(value),
        EncryptionContext={"project": "SkinAnalysis", "purpose": "p3-a04"},
    )["Plaintext"]
    return plaintext.decode("utf-8")


def _encrypt_json(value: Any) -> bytes:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    compressed = zlib.compress(raw, level=9)
    if len(compressed) > 4_000:
        raise PaymentBoundaryError("protected_payload_too_large", "보호 데이터 크기가 허용 범위를 넘었습니다.", 413)
    return _encrypt("zlib-json-v1:" + b64encode(compressed).decode("ascii"))


def _decrypt_json(value: str) -> Any:
    encoded = _decrypt(value)
    if not encoded.startswith("zlib-json-v1:"):
        raise RuntimeError("unsupported protected payload format")
    return json.loads(zlib.decompress(b64decode(encoded.removeprefix("zlib-json-v1:"))).decode("utf-8"))


def _response(status: int, body: Any, *, content_type: str = "application/json") -> dict[str, Any]:
    text = body if isinstance(body, str) and content_type.startswith("text/") else json.dumps(body, ensure_ascii=False)
    return {
        "statusCode": status,
        "headers": {
            "content-type": content_type,
            "cache-control": "no-store",
            "x-content-type-options": "nosniff",
            "content-security-policy": "default-src 'none'; base-uri 'none'; frame-ancestors 'none'",
            "x-frame-options": "DENY",
            "referrer-policy": "no-referrer",
            "permissions-policy": "camera=(), microphone=(), geolocation=()",
            "strict-transport-security": "max-age=31536000; includeSubDomains",
        },
        "body": text,
    }


def _payment_return_response(state: str) -> dict[str, Any]:
    """Return the browser to the configured frontend without putting IDs in the URL."""
    configured = _required_env("PAYMENT_RETURN_URL").strip()
    parsed = urlsplit(configured)
    environment = _required_env("SKINANALYSIS_ENVIRONMENT")
    local_test_url = parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost"}
    if (
        not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.fragment
        or (parsed.scheme != "https" and not (environment == "test" and local_test_url))
    ):
        raise RuntimeError("invalid payment return URL configuration")
    query = dict(parse_qsl(parsed.query, keep_blank_values=True))
    query["nicepayReturn"] = state
    location = urlunsplit((parsed.scheme, parsed.netloc, parsed.path or "/", urlencode(query), ""))
    return {
        "statusCode": 303,
        "headers": {
            "location": location,
            "cache-control": "no-store",
            "referrer-policy": "no-referrer",
            "x-content-type-options": "nosniff",
            "content-security-policy": "default-src 'none'; base-uri 'none'; frame-ancestors 'none'",
            "x-frame-options": "DENY",
            "permissions-policy": "camera=(), microphone=(), geolocation=()",
            "strict-transport-security": "max-age=31536000; includeSubDomains",
        },
        "body": "",
    }


def _json_body(event: Mapping[str, Any]) -> dict[str, Any]:
    body = event.get("body") or "{}"
    if event.get("isBase64Encoded"):
        body = b64decode(body).decode("utf-8")
    if len(body.encode("utf-8")) > _MAX_REQUEST_BYTES:
        raise PaymentBoundaryError("request_too_large", "요청 본문 크기가 허용 범위를 넘었습니다.", 413)
    value = json.loads(body)
    if not isinstance(value, dict):
        raise PaymentBoundaryError("invalid_body", "JSON 객체가 필요합니다.")
    return value


def _callback_body(event: Mapping[str, Any]) -> dict[str, Any]:
    body = event.get("body") or ""
    if event.get("isBase64Encoded"):
        body = b64decode(body).decode("utf-8")
    content_type = str(event.get("headers", {}).get("content-type", "")).lower()
    if "application/json" in content_type:
        return _json_body(event)
    return {key: values[-1] for key, values in parse_qs(body, keep_blank_values=True).items()}


def _bearer(event: Mapping[str, Any]) -> str:
    headers = {str(k).lower(): str(v) for k, v in event.get("headers", {}).items()}
    value = headers.get("authorization", "")
    if not value.startswith("Bearer ") or len(value) <= 7:
        raise PaymentBoundaryError("missing_session", "보호 세션이 필요합니다.", 401)
    return value[7:]


def _participant(event: Mapping[str, Any]) -> str:
    digest = hashlib.sha256(_bearer(event).encode("utf-8")).hexdigest()
    result = _execute(
        """SELECT participant_id::text AS participant_id
           FROM service.participant_session
           WHERE encode(token_digest, 'hex') = :digest AND expires_at > now()""",
        {"digest": digest},
        formatted=True,
    )
    rows = _rows(result)
    if len(rows) != 1:
        raise PaymentBoundaryError("invalid_session", "보호 세션을 확인할 수 없습니다.", 401)
    return str(rows[0]["participant_id"])


def _subject_ref(participant_id: str) -> str:
    return hashlib.sha256(("skinanalysis-p3-a04:" + participant_id).encode("utf-8")).hexdigest()


def _append_audit(
    *,
    action: str,
    zone: str,
    participant_id: str,
    outcome: str = "allowed",
    transaction_id: str | None = None,
) -> None:
    if transaction_id is None:
        tx = _transaction()
        try:
            _append_audit(
                action=action,
                zone=zone,
                participant_id=participant_id,
                outcome=outcome,
                transaction_id=tx,
            )
            _commit(tx)
        except Exception:
            _rollback(tx)
            raise
        return
    _execute("SELECT pg_advisory_xact_lock(734004)", transaction_id=transaction_id)
    subject_ref = _subject_ref(participant_id)
    previous = _rows(
        _execute(
            "SELECT event_hash FROM audit.access_event ORDER BY event_id DESC LIMIT 1",
            transaction_id=transaction_id,
            formatted=True,
        )
    )
    previous_hash = str(previous[0]["event_hash"]) if previous else "GENESIS"
    event_hash = hashlib.sha256(
        f"{previous_hash}|participant|{action}|{zone}|{subject_ref}|{outcome}|{uuid4()}".encode("utf-8")
    ).hexdigest()
    _execute(
        """INSERT INTO audit.access_event
           (actor_role, action, zone, subject_ref, outcome, previous_hash, event_hash)
           VALUES ('participant', :action, :zone, :subject_ref, :outcome, :previous_hash, :event_hash)""",
        {
            "action": action,
            "zone": zone,
            "subject_ref": subject_ref,
            "outcome": outcome,
            "previous_hash": previous_hash,
            "event_hash": event_hash,
        },
        transaction_id=transaction_id,
    )


def _notices(_event: Mapping[str, Any]) -> dict[str, Any]:
    config = _privacy_config()
    return _response(
        200,
        {
            "schema_version": config["version"],
            "beta_activated": os.environ.get("SKINANALYSIS_ENVIRONMENT") == "test",
            "notices": {
                scope: {"version": notice["version"], **config["public_copy"][scope]}
                for scope, notice in config["notices"].items()
            },
            "processor_and_transfer": config["public_copy"]["processor_and_transfer"],
        },
    )


def _start_session(event: Mapping[str, Any]) -> dict[str, Any]:
    if os.environ.get("SKINANALYSIS_ENVIRONMENT") != "test":
        raise PaymentBoundaryError("beta_not_activated", "실제 사용자 경로는 아직 비활성입니다.", 403)
    config = _privacy_config()
    payload = _json_body(event)
    if set(payload) != {"schema_version", "age_gate", "accepted_notices", "contact"}:
        raise PaymentBoundaryError("invalid_session_request", "세션 요청 필드가 올바르지 않습니다.")
    if payload.get("schema_version") != config["version"]:
        raise PaymentBoundaryError("unsupported_schema", "지원하지 않는 보호 schema입니다.")
    if payload.get("age_gate") != config["age_gate"]["allowed_value"]:
        status = 403 if payload.get("age_gate") == config["age_gate"]["blocked_value"] else 422
        raise PaymentBoundaryError("age_confirmation_required", "만 14세 이상 자기확인이 필요합니다.", status)
    accepted = payload.get("accepted_notices")
    required = ("service_terms", "general_personal_information", "sensitive_information")
    if not isinstance(accepted, Mapping) or any(
        accepted.get(scope) != config["notices"][scope]["version"] for scope in required
    ):
        raise PaymentBoundaryError("required_consent_missing", "필수 동의 버전을 확인해 주세요.", 422)
    contact = payload.get("contact")
    if contact is not None:
        if not isinstance(contact, Mapping) or set(contact) != {"type", "value", "notice_version"}:
            raise PaymentBoundaryError("invalid_contact", "선택 연락처 입력 형식이 올바르지 않습니다.")
        if contact.get("type") not in {"email", "sms", "kakao"} or not str(contact.get("value", "")).strip():
            raise PaymentBoundaryError("invalid_contact", "연락 방법과 값을 확인해 주세요.")
        if contact.get("notice_version") != config["notices"]["beta_contact"]["version"]:
            raise PaymentBoundaryError("contact_consent_missing", "선택 연락처 고지 버전이 필요합니다.", 422)

    participant_id = str(uuid4())
    token = secrets.token_urlsafe(32)
    token_digest = hashlib.sha256(token.encode("utf-8")).digest()
    retention_days = int(config["retention"]["service_data_retention_days"])
    tx = _transaction()
    try:
        _execute(
            """INSERT INTO service.participant_session
               (participant_id, token_digest, age_gate, accepted_notice_versions, expires_at)
               VALUES (CAST(:participant_id AS uuid), :token_digest, 'over_or_equal_14', CAST(:accepted AS jsonb),
                       now() + CAST(:retention AS interval))""",
            {
                "participant_id": participant_id,
                "token_digest": token_digest,
                "accepted": json.dumps({scope: accepted[scope] for scope in required}, separators=(",", ":")),
                "retention": f"{retention_days} days",
            },
            transaction_id=tx,
        )
        if contact is not None:
            _execute(
                """INSERT INTO identity.contact_directory
                   (participant_id, contact_type, contact_ciphertext, encryption_key_ref, notice_version, delete_after)
                   VALUES (CAST(:participant_id AS uuid), :contact_type, :ciphertext, :key_ref, :notice_version,
                           now() + CAST(:retention AS interval))""",
                {
                    "participant_id": participant_id,
                    "contact_type": contact["type"],
                    "ciphertext": _encrypt(str(contact["value"]).strip()),
                    "key_ref": _required_env("APPLICATION_DATA_KEY_ARN"),
                    "notice_version": contact["notice_version"],
                    "retention": f"{retention_days} days",
                },
                transaction_id=tx,
            )
        _append_audit(action="session_created", zone="service", participant_id=participant_id, transaction_id=tx)
        _commit(tx)
    except Exception:
        _rollback(tx)
        raise
    expires_at = datetime.now(timezone.utc).timestamp() + retention_days * 86400
    return _response(
        201,
        {
            "participant_id": participant_id,
            "session_token": token,
            "expires_at": datetime.fromtimestamp(expires_at, timezone.utc).isoformat(),
            "notice_versions": {scope: accepted[scope] for scope in required},
        },
    )


def _search(event: Mapping[str, Any]) -> dict[str, Any]:
    params = event.get("queryStringParameters") or {}
    if set(params) != {"query"}:
        raise PaymentBoundaryError("invalid_query", "query 파라미터 하나가 필요합니다.")
    try:
        with _catalog_scope() as catalog:
            result = search_catalog_products(str(params["query"]), catalog)
    except ConsumerAPIError as exc:
        raise PaymentBoundaryError(exc.code, exc.message, exc.status) from exc
    return _response(200, result)


def _pilot_event(event):
    from skin_engine.product_entry import validate_event
    participant_id = _participant(event)
    try:
        payload = validate_event(_json_body(event))
    except ValueError as exc:
        raise PaymentBoundaryError("invalid_event", "허용된 이벤트 metadata만 보낼 수 있습니다.") from exc
    # Event names only: no answer, query, photo, product ID or free text.
    action = "pilot." + payload["event"]
    if payload.get("question_id"):
        action += "." + payload["question_id"]
    _append_audit(action=action, zone="service", participant_id=participant_id)
    return _response(202, {"accepted": True})


def _resolution_request(event):
    participant_id = _participant(event)
    payload = _json_body(event)
    if set(payload) != {"product_name"} or not isinstance(payload["product_name"], str) or not 1 <= len(payload["product_name"].strip()) <= 200:
        raise PaymentBoundaryError("invalid_resolution_request", "제품명만 200자 이내로 입력해 주세요.")
    request_hash = hashlib.sha256((participant_id + "\0" + payload["product_name"].strip()).encode()).hexdigest()
    tx = _transaction()
    try:
        # Serialize per participant; parallel requests cannot bypass the cap.
        session = _rows(_execute("SELECT participant_id::text FROM service.participant_session WHERE participant_id=CAST(:pid AS uuid) AND expires_at>now() FOR UPDATE",
                                {"pid": participant_id}, transaction_id=tx, formatted=True))
        if not session:
            raise PaymentBoundaryError("session_expired", "세션이 만료되었습니다.", 401)
        existing = _rows(_execute("SELECT request_id::text, state FROM service.product_resolution_request WHERE request_hash=:hash AND participant_id=CAST(:pid AS uuid)",
                                 {"hash": request_hash, "pid": participant_id}, transaction_id=tx, formatted=True))
        if existing:
            _commit(tx)
            return _response(200, existing[0])
        count = _rows(_execute("SELECT count(*) AS n FROM service.product_resolution_request WHERE participant_id=CAST(:pid AS uuid)", {"pid": participant_id}, transaction_id=tx, formatted=True))[0]["n"]
        if int(count) >= load("product_entry_flow")["maximum_resolution_requests_per_session"]:
            raise PaymentBoundaryError("resolution_limit", "제품 확인 요청 한도에 도달했습니다.", 429)
        # SELECT-shaped result for the Data API JSON response; expiry cannot be
        # extended by repeated requests beyond the parent session.
        result = _rows(_execute("""WITH created AS (INSERT INTO service.product_resolution_request
            (request_id,request_hash,participant_id,payload_ciphertext,encryption_key_ref,delete_after)
            SELECT CAST(:id AS uuid),:hash,participant_id,:payload,:key,expires_at
            FROM service.participant_session WHERE participant_id=CAST(:pid AS uuid)
            RETURNING request_id, state) SELECT request_id::text, state FROM created""",
            {"id": str(uuid4()), "hash": request_hash, "pid": participant_id,
             "payload": _encrypt_json({"product_name": payload["product_name"].strip()}),
             "key": _required_env("APPLICATION_DATA_KEY_ARN")}, transaction_id=tx, formatted=True))
        _commit(tx)
    except Exception:
        _rollback(tx)
        raise
    _append_audit(action="pilot.ingredient_resolution_started", zone="service", participant_id=participant_id)
    return _response(202, result[0])


def _resolution_status(event):
    participant_id = _participant(event)
    from skin_engine.product_entry import exact_resolution_candidate
    pending = _rows(_execute("""SELECT request_id::text, encode(payload_ciphertext,'base64') AS payload
        FROM service.product_resolution_request WHERE participant_id=CAST(:pid AS uuid)
        AND state='DISCOVERED' AND delete_after>now() ORDER BY created_at LIMIT :limit""",
        {"pid": participant_id, "limit": load("product_entry_flow")["maximum_resolution_requests_per_session"]}, formatted=True))
    if pending:
        # Reconcile only against currently eligible records after a catalog
        # publication. Never send private text to a public source crawler.
        with _catalog_scope() as catalog:
            for row in pending:
                name = _decrypt_json(row['payload'])['product_name']
                product_id = exact_resolution_candidate(name, catalog)
                if product_id:
                    _execute("""UPDATE service.product_resolution_request SET state='PASS',resolved_product_id=:product
                        WHERE request_id=CAST(:id AS uuid) AND participant_id=CAST(:pid AS uuid) AND state='DISCOVERED'""",
                        {"product": product_id, "id": row['request_id'], "pid": participant_id})
                    _append_audit(action="pilot.ingredient_resolution_pass", zone="service", participant_id=participant_id)
    result = _rows(_execute("""SELECT request_id::text, state, resolved_product_id FROM service.product_resolution_request
        WHERE participant_id=CAST(:pid AS uuid) AND delete_after > now() ORDER BY created_at""",
        {"pid": participant_id}, formatted=True))
    return _response(200, {"requests": result, "auto_confirmed": False})


def _intake_draft(event):
    participant_id = _participant(event)
    if event["requestContext"]["http"]["method"] == "GET":
        records = _rows(_execute("SELECT encode(payload_ciphertext,'base64') AS payload FROM care_sensitive.intake_draft WHERE participant_id=CAST(:pid AS uuid) AND delete_after>now()",
                                {"pid": participant_id}, formatted=True))
        return _response(200, {"draft": _decrypt_json(records[0]["payload"]) if records else None})
    from skin_engine.product_entry import validate_draft
    try:
        draft = validate_draft(_json_body(event))
    except (ValueError, TypeError) as exc:
        raise PaymentBoundaryError("invalid_draft", "입력 임시저장 형식이 올바르지 않습니다.") from exc
    _execute("""INSERT INTO care_sensitive.intake_draft(participant_id,payload_ciphertext,encryption_key_ref,delete_after)
        SELECT participant_id,:payload,:key,expires_at FROM service.participant_session WHERE participant_id=CAST(:pid AS uuid)
        ON CONFLICT(participant_id) DO UPDATE SET payload_ciphertext=EXCLUDED.payload_ciphertext,updated_at=now()""",
        {"pid": participant_id, "payload": _encrypt_json(draft), "key": _required_env("APPLICATION_DATA_KEY_ARN")})
    return _response(200, {"saved": True})


def _submit_care(event: Mapping[str, Any]) -> dict[str, Any]:
    participant_id = _participant(event)
    payload = _json_body(event)
    if payload.get("deployment_context") != "real_user":
        raise PaymentBoundaryError("invalid_context", "보호 문진은 real_user 문맥이어야 합니다.")
    try:
        with _catalog_scope() as catalog:
            response = analyze_care_request(payload, catalog, _real_user_consent_gateway=True)
            known_ids = {entry["product"]["product_id"] for entry in catalog["products"]}
    except ConsumerAPIError as exc:
        raise PaymentBoundaryError(exc.code, exc.message, exc.status) from exc
    product_ids = list(payload.get("confirmed_current_product_ids") or [])
    if any(product_id not in known_ids for product_id in product_ids):
        raise PaymentBoundaryError("product_confirmation_required", "확인된 제품만 등록할 수 있습니다.", 422)
    tx = _transaction()
    try:
        _execute(
            "DELETE FROM service.user_product WHERE participant_id=CAST(:participant_id AS uuid)",
            {"participant_id": participant_id},
            transaction_id=tx,
        )
        for product_id in product_ids:
            _execute(
                """INSERT INTO service.user_product (participant_id, product_id, option_confirmed, source_ref)
                   VALUES (CAST(:participant_id AS uuid), :product_id, 'user_confirmed', 'runtime-verified-catalog')""",
                {"participant_id": participant_id, "product_id": product_id},
                transaction_id=tx,
            )
        survey_written = _execute(
            """INSERT INTO care_sensitive.survey_response
               (participant_id, payload_ciphertext, encryption_key_ref, delete_after)
               SELECT participant_id, :payload, :key_ref, expires_at
               FROM service.participant_session
               WHERE participant_id=CAST(:participant_id AS uuid) AND expires_at>now()
               ON CONFLICT (participant_id) DO UPDATE SET payload_ciphertext=EXCLUDED.payload_ciphertext,
                   encryption_key_ref=EXCLUDED.encryption_key_ref, submitted_at=now(),
                   delete_after=LEAST(care_sensitive.survey_response.delete_after, EXCLUDED.delete_after)""",
            {
                "participant_id": participant_id,
                "payload": _encrypt_json(payload),
                "key_ref": _required_env("APPLICATION_DATA_KEY_ARN"),
            },
            transaction_id=tx,
        )
        if int(survey_written.get("numberOfRecordsUpdated", 0)) != 1:
            raise PaymentBoundaryError("session_expired", "세션이 만료되었습니다.", 401)
        result_written = _execute(
            """INSERT INTO care_sensitive.care_result
               (participant_id, payload_ciphertext, encryption_key_ref, policy_version, delete_after)
               SELECT participant_id, :payload, :key_ref, :policy_version, expires_at
               FROM service.participant_session
               WHERE participant_id=CAST(:participant_id AS uuid) AND expires_at>now()
               ON CONFLICT (participant_id) DO UPDATE SET payload_ciphertext=EXCLUDED.payload_ciphertext,
                   encryption_key_ref=EXCLUDED.encryption_key_ref, policy_version=EXCLUDED.policy_version,
                   delete_after=LEAST(care_sensitive.care_result.delete_after, EXCLUDED.delete_after)""",
            {
                "participant_id": participant_id,
                "payload": _encrypt_json(response["result"]),
                "key_ref": _required_env("APPLICATION_DATA_KEY_ARN"),
                "policy_version": str(response["result"]["schema_version"]),
            },
            transaction_id=tx,
        )
        if int(result_written.get("numberOfRecordsUpdated", 0)) != 1:
            raise PaymentBoundaryError("session_expired", "세션이 만료되었습니다.", 401)
        _append_audit(action="care_submitted", zone="sensitive", participant_id=participant_id, transaction_id=tx)
        _commit(tx)
    except Exception:
        _rollback(tx)
        raise
    ready = payload.get("product_context_status") == "registered" and bool(product_ids)
    return _response(
        202,
        {
            "ready_for_payment": ready,
            "payment_required": ready,
            "product_context_status": payload.get("product_context_status"),
            "code": "payment_required" if ready else "product_confirmation_required",
        },
    )


def _read_result(event: Mapping[str, Any]) -> dict[str, Any]:
    participant_id = _participant(event)
    rows = _rows(
        _execute(
            """SELECT encode(r.payload_ciphertext, 'base64') AS payload
               FROM care_sensitive.care_result r
               WHERE r.participant_id=CAST(:participant_id AS uuid)
                 AND EXISTS (
                   SELECT 1 FROM service.purchase_order o
                   WHERE o.participant_id=r.participant_id AND o.state='PAID' AND o.entitlement_granted=true
                 )""",
            {"participant_id": participant_id},
            formatted=True,
        )
    )
    if not rows:
        raise PaymentBoundaryError("payment_required", "결제 완료 후 결과를 볼 수 있습니다.", 402)
    _append_audit(action="care_result_read", zone="sensitive", participant_id=participant_id)
    return _response(200, {"result": _decrypt_json(str(rows[0]["payload"]))})


def _delete_session(event: Mapping[str, Any]) -> dict[str, Any]:
    participant_id = _participant(event)
    subject_ref = _subject_ref(participant_id)
    tx = _transaction()
    try:
        _append_audit(
            action="consent_withdrawn_and_records_deleted",
            zone="all_subject_stores",
            participant_id=participant_id,
            transaction_id=tx,
        )
        _execute(
            """INSERT INTO audit.deletion_tombstone
               (subject_ref, requested_at, operational_deleted_at, backup_expires_at, reason_code)
               VALUES (:subject_ref, now(), now(), now() + interval '7 days', 'consent_withdrawal')
               ON CONFLICT (subject_ref) DO UPDATE SET operational_deleted_at=now(),
                   backup_expires_at=now() + interval '7 days'""",
            {"subject_ref": subject_ref},
            transaction_id=tx,
        )
        deleted = _execute(
            "DELETE FROM service.participant_session WHERE participant_id=CAST(:participant_id AS uuid)",
            {"participant_id": participant_id},
            transaction_id=tx,
        )
        if int(deleted.get("numberOfRecordsUpdated", 0)) != 1:
            raise PaymentBoundaryError("invalid_session", "보호 세션을 확인할 수 없습니다.", 401)
        _commit(tx)
    except Exception:
        _rollback(tx)
        raise
    return _response(
        200,
        {
            "deleted_zones": ["service", "contact", "sensitive"],
            "backup_cleanup_required": True,
            "legal_transaction_records_separate": True,
        },
    )


def _order(order_id: str, *, transaction_id: str | None = None) -> dict[str, Any]:
    rows = _rows(
        _execute(
            """SELECT o.order_id::text AS order_id, o.participant_id::text AS participant_id,
                      o.amount_krw, o.state AS order_state, o.entitlement_granted,
                      p.state AS payment_state,
                      encode(p.provider_tid_digest, 'hex') AS tid_digest,
                      encode(p.provider_tid_ciphertext, 'base64') AS tid_ciphertext
               FROM service.purchase_order o JOIN service.payment p USING (order_id)
               WHERE o.order_id::text = :order_id""",
            {"order_id": order_id},
            transaction_id=transaction_id,
            formatted=True,
        )
    )
    if len(rows) != 1:
        raise PaymentBoundaryError("order_not_found", "주문을 확인할 수 없습니다.", 404)
    return rows[0]


def _owned_order(order_id: str, participant_id: str) -> dict[str, Any]:
    order = _order(order_id)
    if order["participant_id"] != participant_id:
        raise PaymentBoundaryError("order_forbidden", "주문 접근 권한이 없습니다.", 403)
    return order


def _create_order(event: Mapping[str, Any]) -> dict[str, Any]:
    participant_id = _participant(event)
    payload = _json_body(event)
    if payload.get("productCode", INITIAL_PRODUCT_CODE) != INITIAL_PRODUCT_CODE:
        raise PaymentBoundaryError("unsupported_product", "결제 가능한 상품이 아닙니다.")
    order_id = str(uuid4())
    payment_id = str(uuid4())
    environment = _required_env("SKINANALYSIS_ENVIRONMENT")
    tx = _transaction()
    try:
        eligibility = _rows(
            _execute(
                """SELECT
                     EXISTS (SELECT 1 FROM care_sensitive.care_result WHERE participant_id=CAST(:participant_id AS uuid)) AS has_result,
                     EXISTS (SELECT 1 FROM service.user_product WHERE participant_id=CAST(:participant_id AS uuid)) AS has_product""",
                {"participant_id": participant_id},
                transaction_id=tx,
                formatted=True,
            )
        )
        if not eligibility or not eligibility[0].get("has_result") or not eligibility[0].get("has_product"):
            raise PaymentBoundaryError(
                "product_confirmation_required",
                "확인된 제품과 문진 결과가 있어야 결제를 시작할 수 있습니다.",
                422,
            )
        existing = _rows(
            _execute(
                """SELECT order_id::text AS order_id, amount_krw, goods_name
                   FROM service.purchase_order
                   WHERE participant_id=CAST(:participant_id AS uuid) AND product_code=:product_code""",
                {"participant_id": participant_id, "product_code": INITIAL_PRODUCT_CODE},
                transaction_id=tx,
                formatted=True,
            )
        )
        if existing:
            _commit(tx)
            return _response(
                200,
                {
                    "orderId": existing[0]["order_id"],
                    "amount": int(existing[0]["amount_krw"]),
                    "goodsName": existing[0]["goods_name"],
                },
            )
        _execute(
            """INSERT INTO service.purchase_order
               (order_id, participant_id, product_code, goods_name, amount_krw, state)
               VALUES (CAST(:order_id AS uuid), CAST(:participant_id AS uuid), :product_code, :goods_name, :amount, 'CREATED')""",
            {
                "order_id": order_id,
                "participant_id": participant_id,
                "product_code": INITIAL_PRODUCT_CODE,
                "goods_name": INITIAL_PRODUCT_NAME,
                "amount": INITIAL_AMOUNT_KRW,
            },
            transaction_id=tx,
        )
        _execute(
            """INSERT INTO service.payment
               (payment_id, order_id, provider, environment, state, amount_krw)
               VALUES (CAST(:payment_id AS uuid), CAST(:order_id AS uuid), 'NICEPAY', :environment, 'CREATED', :amount)""",
            {
                "payment_id": payment_id,
                "order_id": order_id,
                "environment": environment,
                "amount": INITIAL_AMOUNT_KRW,
            },
            transaction_id=tx,
        )
        _commit(tx)
    except Exception:
        _rollback(tx)
        raise
    return _response(201, {"orderId": order_id, "amount": INITIAL_AMOUNT_KRW, "goodsName": INITIAL_PRODUCT_NAME})


def _window(event: Mapping[str, Any]) -> dict[str, Any]:
    participant_id = _participant(event)
    payload = _json_body(event)
    order_id = str(payload.get("orderId", ""))
    order = _owned_order(order_id, participant_id)
    if int(order["amount_krw"]) != INITIAL_AMOUNT_KRW or order["payment_state"] not in {"CREATED", "AUTH_PENDING"}:
        raise PaymentBoundaryError("invalid_order_state", "현재 주문 상태에서 결제를 시작할 수 없습니다.", 409)
    tx = _transaction()
    try:
        _execute(
            """UPDATE service.payment SET state='AUTH_PENDING', updated_at=now()
               WHERE order_id::text=:order_id AND state IN ('CREATED','AUTH_PENDING')""",
            {"order_id": order_id},
            transaction_id=tx,
        )
        _execute(
            """UPDATE service.purchase_order SET state='AUTH_PENDING', updated_at=now()
               WHERE order_id::text=:order_id AND state IN ('CREATED','AUTH_PENDING')""",
            {"order_id": order_id},
            transaction_id=tx,
        )
        _commit(tx)
    except Exception:
        _rollback(tx)
        raise
    context = event.get("requestContext", {}).get("http", {})
    host = str(event.get("requestContext", {}).get("domainName", ""))
    if not host or context.get("protocol", "HTTP/1.1").upper().startswith("HTTP") is False:
        raise PaymentBoundaryError("https_required", "결제 반환 주소를 만들 수 없습니다.", 500)
    return_url = f"https://{host}/api/v1/payments/nicepay/callback"
    return _response(
        200,
        {
            "clientId": _nicepay_client().client_key,
            "method": "card",
            "orderId": order_id,
            "amount": INITIAL_AMOUNT_KRW,
            "goodsName": INITIAL_PRODUCT_NAME,
            "returnUrl": return_url,
        },
    )


def _set_result(
    order_id: str,
    provider: Mapping[str, Any],
    *,
    transaction_id: str | None = None,
) -> None:
    if transaction_id is None:
        tx = _transaction()
        try:
            _set_result(order_id, provider, transaction_id=tx)
            _commit(tx)
        except Exception:
            _rollback(tx)
            raise
        return
    client = _nicepay_client()
    if not client.verify_transaction(provider):
        raise PaymentBoundaryError("invalid_provider_result", "결제사 응답을 검증할 수 없습니다.", 502)
    order = _order(order_id, transaction_id=transaction_id)
    if str(provider.get("orderId")) != order_id or int(provider.get("amount", -1)) != INITIAL_AMOUNT_KRW:
        raise PaymentBoundaryError("provider_result_mismatch", "결제사 응답이 주문과 일치하지 않습니다.", 502)
    provider_tid = str(provider.get("tid", ""))
    if order["tid_digest"] and order["tid_digest"] != hashlib.sha256(provider_tid.encode("utf-8")).hexdigest():
        raise PaymentBoundaryError("transaction_mismatch", "주문 거래번호가 일치하지 않습니다.", 409)
    status = str(provider.get("status", ""))
    if status == "paid" and provider.get("resultCode") == "0000":
        state, entitlement, allowed = "PAID", True, ("APPROVAL_PENDING", "PAID")
    elif status in {"failed", "expired"}:
        state, entitlement, allowed = "FAILED", False, ("CREATED", "AUTH_PENDING", "APPROVAL_PENDING", "FAILED")
    elif status == "cancelled":
        state, entitlement, allowed = "REFUNDED", False, ("PAID", "REFUND_PENDING", "REFUNDED")
    elif status == "partialCancelled":
        state, entitlement, allowed = "REFUND_PENDING", False, ("PAID", "REFUND_PENDING")
    elif status == "ready":
        state, entitlement, allowed = "APPROVAL_PENDING", False, ("AUTH_PENDING", "APPROVAL_PENDING")
    else:
        raise PaymentBoundaryError("unknown_provider_state", "알 수 없는 결제 상태입니다.", 502)
    allowed_sql = ",".join(f"'{value}'" for value in allowed)
    updated = _execute(
        f"""UPDATE service.payment SET state=:state, updated_at=now()
            WHERE order_id::text=:order_id AND state IN ({allowed_sql})""",
        {"state": state, "order_id": order_id},
        transaction_id=transaction_id,
    )
    if int(updated.get("numberOfRecordsUpdated", 0)) != 1:
        raise PaymentBoundaryError("illegal_state_transition", "현재 결제 상태를 안전하게 변경할 수 없습니다.", 409)
    _execute(
        """UPDATE service.purchase_order SET state=:state, entitlement_granted=:entitlement, updated_at=now()
           WHERE order_id::text=:order_id""",
        {"state": state, "entitlement": entitlement, "order_id": order_id},
        transaction_id=transaction_id,
    )
    if state in {"PAID", "REFUNDED", "REFUND_PENDING"}:
        record = {
            "order_id": order_id,
            "provider": "NICEPAY",
            "environment": _required_env("SKINANALYSIS_ENVIRONMENT"),
            "amount_krw": INITIAL_AMOUNT_KRW,
            "state": state,
        }
        _execute(
            """INSERT INTO legal_records.transaction_record
               (order_ref, subject_ref, record_class, record_ciphertext, encryption_key_ref, retain_until)
               SELECT o.order_id, :subject_ref, 'payment_and_supply', :ciphertext, :key_ref,
                      now() + interval '5 years'
               FROM service.purchase_order o WHERE o.order_id::text=:order_id
               ON CONFLICT (order_ref) DO UPDATE SET record_ciphertext=EXCLUDED.record_ciphertext,
                   encryption_key_ref=EXCLUDED.encryption_key_ref,
                   retain_until=GREATEST(legal_records.transaction_record.retain_until, EXCLUDED.retain_until)""",
            {
                "order_id": order_id,
                "subject_ref": _subject_ref(str(order["participant_id"])),
                "ciphertext": _encrypt_json(record),
                "key_ref": _required_env("APPLICATION_DATA_KEY_ARN"),
            },
            transaction_id=transaction_id,
        )


def _callback(event: Mapping[str, Any]) -> dict[str, Any]:
    payload = _callback_body(event)
    client = _nicepay_client()
    if payload.get("authResultCode") != "0000" or not client.verify_callback(payload):
        raise PaymentBoundaryError("invalid_callback", "결제 인증 결과를 검증할 수 없습니다.")
    order_id = str(payload.get("orderId", ""))
    tid = str(payload.get("tid", ""))
    if not tid or int(payload.get("amount", -1)) != INITIAL_AMOUNT_KRW:
        raise PaymentBoundaryError("amount_mismatch", "서버 주문 금액과 결제 금액이 일치하지 않습니다.")
    order = _order(order_id)
    if int(order["amount_krw"]) != INITIAL_AMOUNT_KRW:
        raise PaymentBoundaryError("amount_mismatch", "서버 주문 금액과 결제 금액이 일치하지 않습니다.")
    digest = hashlib.sha256(tid.encode("utf-8")).digest()
    ciphertext = _encrypt(tid)
    tx = _transaction()
    try:
        claim = _execute(
            """UPDATE service.payment SET state='APPROVAL_PENDING', provider_tid_digest=:digest,
                      provider_tid_ciphertext=:ciphertext, encryption_key_ref=:key_ref, updated_at=now()
               WHERE order_id::text=:order_id AND state='AUTH_PENDING'""",
            {
                "digest": digest,
                "ciphertext": ciphertext,
                "key_ref": _required_env("APPLICATION_DATA_KEY_ARN"),
                "order_id": order_id,
            },
            transaction_id=tx,
        )
        if int(claim.get("numberOfRecordsUpdated", 0)) == 1:
            _execute(
                """UPDATE service.purchase_order SET state='APPROVAL_PENDING', updated_at=now()
                   WHERE order_id::text=:order_id AND state='AUTH_PENDING'""",
                {"order_id": order_id},
                transaction_id=tx,
            )
        _commit(tx)
    except Exception:
        _rollback(tx)
        raise
    if int(claim.get("numberOfRecordsUpdated", 0)) == 0:
        current = _order(order_id)
        if current["tid_digest"] != hashlib.sha256(tid.encode("utf-8")).hexdigest():
            raise PaymentBoundaryError("transaction_mismatch", "주문 거래번호가 일치하지 않습니다.", 409)
        return _payment_return_response("paid" if current["payment_state"] == "PAID" else "processing")
    try:
        provider = client.approve(tid, INITIAL_AMOUNT_KRW)
    except AmbiguousProviderResult:
        return _payment_return_response("processing")
    _set_result(order_id, provider)
    state = _order(order_id)["payment_state"]
    return _payment_return_response("paid" if state == "PAID" else "processing")


def _webhook(event: Mapping[str, Any]) -> dict[str, Any]:
    payload = _json_body(event)
    client = _nicepay_client()
    if not client.verify_transaction(payload):
        # NICEPAY validates a webhook URL by sending a dummy payment notice and
        # requiring an exact HTTP 200 / "OK" response.  Untrusted notices are
        # acknowledged without any lookup or state mutation; only a verified
        # transaction reaches the payment state machine below.
        print(
            json.dumps(
                {
                    "level": "warning",
                    "code": "untrusted_webhook_ignored",
                    "path": "/api/v1/payments/nicepay/webhook",
                    "status": 200,
                }
            )
        )
        return _response(200, "OK", content_type="text/html;charset=utf-8")
    order_id = str(payload.get("orderId", ""))
    order = _order(order_id)
    tid = str(payload.get("tid", ""))
    if int(payload.get("amount", -1)) != int(order["amount_krw"]):
        raise PaymentBoundaryError("amount_mismatch", "서버 주문 금액과 결제 금액이 일치하지 않습니다.")
    if order["tid_digest"] and order["tid_digest"] != hashlib.sha256(tid.encode("utf-8")).hexdigest():
        raise PaymentBoundaryError("transaction_mismatch", "주문 거래번호가 일치하지 않습니다.", 409)
    fingerprint = hashlib.sha256(
        json.dumps(
            {key: payload.get(key) for key in ("tid", "cancelledTid", "orderId", "amount", "ediDate", "status")},
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()
    tx = _transaction()
    try:
        inserted = _execute(
            """INSERT INTO service.payment_event
               (order_id, event_fingerprint, event_type, provider_status, amount_krw)
               VALUES (CAST(:order_id AS uuid), :fingerprint, 'webhook', :status, :amount)
               ON CONFLICT (event_fingerprint) DO NOTHING""",
            {"order_id": order_id, "fingerprint": fingerprint, "status": str(payload.get("status", "")), "amount": INITIAL_AMOUNT_KRW},
            transaction_id=tx,
        )
        if int(inserted.get("numberOfRecordsUpdated", 0)) == 1:
            if order["payment_state"] == "AUTH_PENDING":
                ciphertext = _encrypt(tid)
                advanced = _execute(
                    """UPDATE service.payment
                       SET state='APPROVAL_PENDING', provider_tid_digest=:digest,
                           provider_tid_ciphertext=:ciphertext,
                           encryption_key_ref=:key_ref, updated_at=now()
                       WHERE order_id::text=:order_id AND state='AUTH_PENDING'
                         AND provider_tid_digest IS NULL""",
                    {
                        "digest": hashlib.sha256(tid.encode("utf-8")).digest(),
                        "ciphertext": ciphertext,
                        "key_ref": _required_env("APPLICATION_DATA_KEY_ARN"),
                        "order_id": order_id,
                    },
                    transaction_id=tx,
                )
                if int(advanced.get("numberOfRecordsUpdated", 0)) != 1:
                    raise PaymentBoundaryError(
                        "webhook_state_conflict",
                        "결제 통보 상태를 안전하게 반영할 수 없습니다.",
                        409,
                    )
                _execute(
                    """UPDATE service.purchase_order
                       SET state='APPROVAL_PENDING', updated_at=now()
                       WHERE order_id::text=:order_id AND state='AUTH_PENDING'""",
                    {"order_id": order_id},
                    transaction_id=tx,
                )
            _set_result(order_id, payload, transaction_id=tx)
        _commit(tx)
    except Exception:
        _rollback(tx)
        raise
    return _response(200, "OK", content_type="text/html;charset=utf-8")


def _reconcile(event: Mapping[str, Any]) -> dict[str, Any]:
    participant_id = _participant(event)
    order_id = str(_json_body(event).get("orderId", ""))
    order = _owned_order(order_id, participant_id)
    if not order["tid_ciphertext"]:
        raise PaymentBoundaryError("transaction_missing", "조회할 결제 거래가 없습니다.", 409)
    provider = _nicepay_client().inquire(_decrypt(order["tid_ciphertext"]))
    _set_result(order_id, provider)
    return _response(200, {"state": _order(order_id)["payment_state"]})


def _cancel(event: Mapping[str, Any]) -> dict[str, Any]:
    participant_id = _participant(event)
    payload = _json_body(event)
    order_id = str(payload.get("orderId", ""))
    order = _owned_order(order_id, participant_id)
    if order["payment_state"] in {"CANCELLED", "REFUNDED"}:
        return _response(200, {"state": order["payment_state"]})
    if order["payment_state"] != "PAID" or not order["tid_ciphertext"]:
        raise PaymentBoundaryError("invalid_cancel_state", "현재 결제 상태에서 취소할 수 없습니다.", 409)
    claimed = _execute(
        "UPDATE service.payment SET state='REFUND_PENDING', updated_at=now() WHERE order_id::text=:order_id AND state='PAID'",
        {"order_id": order_id},
    )
    if int(claimed.get("numberOfRecordsUpdated", 0)) != 1:
        return _response(202, {"state": _order(order_id)["payment_state"]})
    _execute(
        "UPDATE service.purchase_order SET state='REFUND_PENDING', entitlement_granted=false, updated_at=now() WHERE order_id::text=:order_id",
        {"order_id": order_id},
    )
    try:
        provider = _nicepay_client().cancel(
            _decrypt(order["tid_ciphertext"]), INITIAL_AMOUNT_KRW, str(payload.get("reason", "구매 철회"))
        )
    except AmbiguousProviderResult:
        return _response(202, {"state": "REFUND_PENDING", "reconciliationRequired": True})
    _set_result(order_id, provider)
    return _response(200, {"state": _order(order_id)["payment_state"]})


def _support(event: Mapping[str, Any]) -> dict[str, Any]:
    participant_id = _participant(event)
    payload = _json_body(event)
    category = str(payload.get("category", ""))
    allowed = {"payment_issue", "cancellation_withdrawal", "service_error", "privacy_request", "other"}
    body = payload.get("body")
    if category not in allowed or not isinstance(body, str) or not body.strip() or len(body.encode("utf-8")) > 4_000:
        raise PaymentBoundaryError("invalid_support_request", "문의 범주 또는 내용이 올바르지 않습니다.")
    ciphertext = _encrypt(body.strip())
    case_id = str(uuid4())
    written = _execute(
        """INSERT INTO care_sensitive.support_case
           (case_id, participant_id, category, body_ciphertext, encryption_key_ref, delete_after)
           SELECT CAST(:case_id AS uuid), participant_id, :category, :body, :key_ref, expires_at
           FROM service.participant_session
           WHERE participant_id=CAST(:participant_id AS uuid) AND expires_at>now()""",
        {
            "case_id": case_id,
            "participant_id": participant_id,
            "category": category,
            "body": ciphertext,
            "key_ref": _required_env("APPLICATION_DATA_KEY_ARN"),
        },
    )
    if int(written.get("numberOfRecordsUpdated", 0)) != 1:
        raise PaymentBoundaryError("session_expired", "세션이 만료되었습니다.", 401)
    return _response(201, {"caseId": case_id, "status": "OPEN"})


def handler(event: Mapping[str, Any], _context: Any) -> dict[str, Any]:
    path = str(event.get("rawPath", ""))
    method = str(event.get("requestContext", {}).get("http", {}).get("method", "GET")).upper()
    try:
        if path == "/health" and method == "GET":
            return _response(
                200,
                {
                    "status": "ok",
                    "environment": os.environ.get("SKINANALYSIS_ENVIRONMENT", "unknown"),
                    "publicPilotEnabled": os.environ.get("PUBLIC_PILOT_ENABLED") == "true",
                },
            )
        if os.environ.get("SKINANALYSIS_ENVIRONMENT") == "production" and os.environ.get("PUBLIC_PILOT_ENABLED") != "true":
            return _response(503, {"code": "public_pilot_disabled"})
        routes = {
            ("GET", "/api/v1/beta/notices"): _notices,
            ("POST", "/api/v1/beta/session"): _start_session,
            ("GET", "/api/v1/products"): _search,
            ("POST", "/api/v1/products/resolution"): _resolution_request,
            ("GET", "/api/v1/products/resolution"): _resolution_status,
            ("POST", "/api/v1/beta/events"): _pilot_event,
            ("GET", "/api/v1/beta/draft"): _intake_draft,
            ("PUT", "/api/v1/beta/draft"): _intake_draft,
            ("POST", "/api/v1/beta/care"): _submit_care,
            ("GET", "/api/v1/beta/result"): _read_result,
            ("DELETE", "/api/v1/beta/session"): _delete_session,
            ("POST", "/api/v1/payments/orders"): _create_order,
            ("POST", "/api/v1/payments/window"): _window,
            ("POST", "/api/v1/payments/nicepay/callback"): _callback,
            ("POST", "/api/v1/payments/nicepay/webhook"): _webhook,
            ("POST", "/api/v1/payments/reconcile"): _reconcile,
            ("POST", "/api/v1/payments/cancel"): _cancel,
            ("POST", "/api/v1/support/cases"): _support,
        }
        route = routes.get((method, path))
        if route is None:
            return _response(404, {"code": "not_found"})
        return route(event)
    except PaymentBoundaryError as exc:
        print(json.dumps({"level": "warning", "code": exc.code, "path": path, "status": exc.status}))
        return _response(exc.status, {"code": exc.code, "message": exc.message})
    except Exception:
        print(json.dumps({"level": "error", "code": "internal_error", "path": path, "status": 500}))
        return _response(500, {"code": "internal_error"})
