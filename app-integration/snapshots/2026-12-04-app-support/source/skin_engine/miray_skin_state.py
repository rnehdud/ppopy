"""Versioned sensitive skin-state input contract.

This module validates plaintext only before an injected encryptor is called.
It does not enable a route, database role, consent, or production feature flag.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
import hashlib
import os
from typing import Any, Callable

from . import config_loader
from .app_account_access import AccountAccessService
from .app_account_postgres import PostgresAccountRepository, _rows
from .app_history_lock import lock_active_history_participant
from .app_participant_context import require_server_participant_context


CONTRACT_VERSION = "1.0.0"
_TOP_KEYS = {
    "version", "kind", "observed_at", "concern_presence", "persistence",
    "recent_change", "discomfort_presence", "discomfort_types",
    "sensitivity_history",
}


def _config() -> dict[str, Any]:
    value = config_loader.load("miray_skin_state")
    if value["version"] != CONTRACT_VERSION:
        raise ValueError("unsupported skin-state config version")
    return value


def _timestamp(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("observed_at must be an ISO-8601 UTC timestamp")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("observed_at must be an ISO-8601 UTC timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() != timedelta(0):
        raise ValueError("observed_at must be an ISO-8601 UTC timestamp")
    return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def validate_skin_state(value: object) -> dict[str, Any]:
    config = _config()
    if not isinstance(value, dict) or set(value) != _TOP_KEYS:
        raise ValueError("invalid skin-state contract")
    if value.get("version") != CONTRACT_VERSION or value.get("kind") not in config["record_kinds"]:
        raise ValueError("invalid skin-state version or kind")

    normalized: dict[str, Any] = {
        "version": CONTRACT_VERSION,
        "kind": value["kind"],
        "observed_at": _timestamp(value["observed_at"]),
    }
    for field in (
        "concern_presence", "persistence", "recent_change",
        "discomfort_presence", "sensitivity_history",
    ):
        if value.get(field) not in config["fields"][field]:
            raise ValueError(f"invalid skin-state field: {field}")
        normalized[field] = value[field]

    details = value.get("discomfort_types")
    allowed_details = set(config["fields"]["discomfort_types"])
    if not isinstance(details, list) or any(not isinstance(item, str) or item not in allowed_details for item in details):
        raise ValueError("invalid discomfort types")
    if len(details) != len(set(details)) or len(details) > len(allowed_details):
        raise ValueError("invalid discomfort types")
    if (value["discomfort_presence"] == "reported") != bool(details):
        raise ValueError("discomfort details must match reported presence")
    normalized["discomfort_types"] = list(details)

    if value["concern_presence"] != "reported":
        if value["persistence"] not in {"not_applicable", "unknown", "not_asked", "user_refused"}:
            raise ValueError("persistence requires a reported concern")
        if value["recent_change"] not in {"not_applicable", "unknown", "not_asked", "user_refused"}:
            raise ValueError("recent change requires a reported concern")
    return normalized


def home_task_for_skin_state(value: object) -> dict[str, str] | None:
    """Return only a neutral task. Never diagnose or infer a cause."""
    state = validate_skin_state(value)
    templates = _config()["home_tasks"]["templates"]
    if state["discomfort_presence"] == "reported":
        return dict(templates["reported_discomfort"])
    if state["recent_change"] == "worse":
        return dict(templates["reported_skin_change"])
    return None


def prepare_encrypted_skin_state_record(
    value: object,
    *,
    participant: object,
    sensitive_consent: object,
    access: AccountAccessService,
    encrypt: Callable[[bytes], tuple[bytes, str]],
) -> dict[str, Any]:
    """Authorize storage, validate plaintext, then return ciphertext metadata."""
    context = require_server_participant_context(participant)
    requirement = access.requirement(
        "record_storage",
        participant=context,
        sensitive_consent=sensitive_consent,
    )
    if requirement != "available":
        raise PermissionError(requirement)
    normalized = validate_skin_state(value)
    plaintext = json.dumps(normalized, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ciphertext, key_ref = encrypt(plaintext)
    if not isinstance(ciphertext, bytes) or not ciphertext or not isinstance(key_ref, str) or not key_ref:
        raise ValueError("encryptor must return ciphertext and a key reference")
    config = _config()
    return {
        "category": config["storage"]["categories"][normalized["kind"]],
        "payload_ciphertext": ciphertext,
        "encryption_key_ref": key_ref,
    }


class PostgresSkinStateRepository:
    """Disabled composition seam for an authenticated future HTTP route."""

    def __init__(
        self,
        execute: Callable[..., dict[str, Any]],
        begin: Callable[[], str],
        commit: Callable[[str], None],
        rollback: Callable[[str], None],
        *,
        accounts: PostgresAccountRepository,
        access: AccountAccessService,
        encrypt: Callable[[bytes], tuple[bytes, str]],
        random_bytes: Callable[[int], bytes] = os.urandom,
        history_notice_version: str | None = None,
        history_storage_authorized: Callable[[], bool] | None = None,
        access_in_transaction: Callable[[object], AccountAccessService] | None = None,
    ):
        self.execute = execute
        self.begin = begin
        self.commit = commit
        self.rollback = rollback
        self.accounts = accounts
        self.access = access
        self.encrypt = encrypt
        self.random_bytes = random_bytes
        if history_notice_version is not None and (not isinstance(history_notice_version, str) or not history_notice_version.strip()):
            raise ValueError("exact separate history notice version required")
        self.history_notice_version = history_notice_version
        self.history_storage_authorized = history_storage_authorized
        if access_in_transaction is not None and not callable(access_in_transaction):
            raise TypeError("transaction-scoped access factory required")
        self.access_in_transaction = access_in_transaction

    def save(
        self,
        value: object,
        *,
        participant: object,
        sensitive_consent: object,
    ) -> dict[str, bool]:
        context = require_server_participant_context(participant)
        validate_skin_state(value)
        def require_history_authority():
            if self.history_storage_authorized is not None and self.history_storage_authorized() is not True:
                raise PermissionError("published separate history notice required")
        require_history_authority()
        account_ref = self.accounts.account_for_participant(
            participant_id=context.participant_id,
        )
        transaction_id = self.begin()
        try:
            lock_active_history_participant(self.execute, account_ref=account_ref,
                participant_id=context.participant_id, transaction_id=transaction_id)
            # Hold account/session/consent rows until the encrypted insert commits.
            # A withdrawal that commits first is denied here; a later withdrawal
            # waits for this insert and can include it in its deletion sweep.
            notices = config_loader.load("beta_privacy")["notices"]
            version_clause = " AND c.notice_version=:history_notice_version" if self.history_notice_version is not None else ""
            rows = _rows(self.execute(
                """SELECT c.consent_ref FROM service.app_history_consent c
                   JOIN identity.app_account a USING(account_ref)
                   JOIN service.app_account_participant m USING(account_ref)
                   JOIN service.participant_session p USING(participant_id)
                   WHERE c.account_ref=:account_ref AND c.status='ACTIVE'
                     AND a.state='ACTIVE' AND c.granted_at<=clock_timestamp()
                     AND c.policy=:history_policy
                     AND m.participant_id=CAST(:participant_id AS uuid)
                     AND p.expires_at>clock_timestamp()
                     AND p.accepted_notice_versions->>'service_terms'=:terms
                     AND p.accepted_notice_versions->>'general_personal_information'=:general
                     AND p.accepted_notice_versions->>'sensitive_information'=:sensitive
                   """ + version_clause + " ORDER BY c.granted_at DESC LIMIT 2 FOR SHARE OF c",
                {
                    "account_ref": account_ref,
                    "participant_id": context.participant_id,
                    "history_policy": _config()["storage"]["history_policy"],
                    "terms": notices["service_terms"]["version"],
                    "general": notices["general_personal_information"]["version"],
                    "sensitive": notices["sensitive_information"]["version"],
                    **({"history_notice_version":self.history_notice_version} if self.history_notice_version is not None else {}),
                },
                transaction_id=transaction_id, formatted=True,
            ))
            if len(rows) != 1:
                raise PermissionError("exactly one current account/session/history consent required")
            require_history_authority()
            record = prepare_encrypted_skin_state_record(
                value, participant=context, sensitive_consent=sensitive_consent,
                access=(self.access_in_transaction(transaction_id) if self.access_in_transaction is not None else self.access),
                encrypt=self.encrypt,
            )
            # Encryption may wait for another service. Recheck trusted notice
            # authority before publishing its output or committing a write.
            require_history_authority()
            entropy = self.random_bytes(32)
            if not isinstance(entropy, bytes) or len(entropy) != 32:
                raise ValueError("record reference entropy must be 32 bytes")
            record_ref = "sha256:" + hashlib.sha256(entropy).hexdigest()
            require_history_authority()
            self.execute(
                """INSERT INTO care_sensitive.app_history_record(
                       record_ref,account_ref,consent_ref,category,payload_ciphertext,
                       encryption_key_ref,first_collected_at,delete_after,state)
                   VALUES(:record_ref,:account_ref,:consent_ref,:category,
                       :payload_ciphertext,:encryption_key_ref,clock_timestamp(),
                       NULL,'ACTIVE')""",
                {"record_ref": record_ref,"account_ref": account_ref,
                 "consent_ref": rows[0]["consent_ref"], **record},
                transaction_id=transaction_id,
            )
            require_history_authority()
        except Exception:
            self.rollback(transaction_id)
            raise
        # An unconfirmed COMMIT must not trigger rollback or another write.
        self.commit(transaction_id)
        # Deliberately expose no account, consent, record or encryption refs.
        return {"saved": True}
