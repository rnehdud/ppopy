"""Bind optional-history activation to the exact operator-reviewed TEST notice.

Publication is an operator attestation in trusted deployment settings, never a
request field. The builder leaves that attestation false until the exact notice
has actually been published and read back under a separate approval.
"""
from collections.abc import Mapping
import hashlib
import json

from .config_loader import load


def history_notice_document() -> dict:
    config = load("app_history_consent")
    return {
        "schema_version": "1.0.0",
        "notice": {key: value for key, value in config["notice"].items() if key != "published"},
    }


def history_notice_bytes() -> bytes:
    return (json.dumps(history_notice_document(), ensure_ascii=False, sort_keys=True,
                       separators=(",", ":")) + "\n").encode("utf-8")


def history_notice_sha256() -> str:
    return hashlib.sha256(history_notice_bytes()).hexdigest()


def history_notice_url() -> str:
    config = load("app_history_consent")
    return load("app_public_disclosure")["first_party_origin"] + config["publication_review"]["path"]


def history_consent_test_enabled(environment: Mapping[str, str]) -> bool:
    """Read/withdraw remain available without renewing publication or consent."""
    return all((
        environment.get("SKINANALYSIS_ENVIRONMENT") == "test",
        environment.get("AWS_REGION") == "ap-northeast-2",
        environment.get("PUBLIC_PILOT_ENABLED") == "false",
        environment.get("APP_INTAKE_OPEN") == "false",
        environment.get("APP_PURCHASE_OPEN") == "false",
        environment.get("LOG_PAYLOADS_ALLOWED") == "false",
        environment.get("APP_AUTH_TEST_ENABLED") == "true",
        environment.get("APP_HISTORY_CONSENT_TEST_ENABLED") == "true",
    ))


def history_notice_test_enabled(environment: Mapping[str, str]) -> bool:
    """A grant/storage additionally requires exact publication attestation."""
    config = load("app_history_consent")
    return all((
        history_consent_test_enabled(environment),
        environment.get("APP_HISTORY_NOTICE_PUBLICATION_VERIFIED") == "true",
        environment.get("APP_HISTORY_NOTICE_VERSION") == config["notice"]["version"],
        environment.get("APP_HISTORY_NOTICE_SHA256") == history_notice_sha256(),
        environment.get("APP_HISTORY_NOTICE_URL") == history_notice_url(),
    ))
