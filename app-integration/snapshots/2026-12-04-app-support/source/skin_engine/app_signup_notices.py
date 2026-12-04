"""Exact supported signup profiles; optional history is never inferred as accepted."""

from typing import Any


MEMBER_NOTICE_KEYS = ("service_terms", "general_personal_information", "sensitive_information")


def required_signup_versions(policy: dict[str, Any], keys: object) -> dict[str, str]:
    if not isinstance(keys, list) or keys not in (
        list(MEMBER_NOTICE_KEYS), [*MEMBER_NOTICE_KEYS, "history_storage"],
    ):
        raise ValueError("supported exact signup notice profile required")
    notices = policy.get("notices")
    if not isinstance(notices, dict):
        raise ValueError("current signup notices required")
    versions = {}
    for key in keys:
        notice = notices.get(key)
        version = notice.get("version") if isinstance(notice, dict) else None
        if not isinstance(version, str) or not version.strip():
            raise ValueError("current versioned signup notice required")
        versions[key] = version
    return versions


def history_signup_binding(history: dict[str, Any], policy: dict[str, Any], keys: object) -> tuple[str, str] | None:
    """Only a trusted exact-version profile can include storage in sensitive consent."""
    required = required_signup_versions(policy, keys)
    basis = history.get("signup_storage_basis")
    if basis is None:
        return ("history_storage", required["history_storage"]) if "history_storage" in required else None
    if (not isinstance(basis, dict) or set(basis) != {"accepted_notice_key", "notice_version"}
            or basis["accepted_notice_key"] != "sensitive_information" or "history_storage" in required
            or basis["notice_version"] != required["sensitive_information"]
            or basis["notice_version"] != history["notice"]["version"]):
        raise ValueError("exact merged sensitive history notice binding required")
    return ("sensitive_information", required["sensitive_information"])
