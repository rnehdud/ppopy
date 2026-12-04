"""Shared, fail-closed reservation gate for unauthenticated app session issuance.

Only an HMAC of the API Gateway source IP reaches PostgreSQL. The two fixed
windows are reserved in one transaction; exhausting either rolls both back.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
from typing import Any, Callable

from .app_account_postgres import _rows
from .config_loader import load


class PostgresAppProtectionIssueGate:
    def __init__(
        self,
        execute: Callable[..., dict[str, Any]],
        begin: Callable[[], str],
        commit: Callable[[str], None],
        rollback: Callable[[str], None],
        *,
        hmac_key: bytes,
    ) -> None:
        if not isinstance(hmac_key, bytes) or len(hmac_key) < 32:
            raise ValueError("rate-limit HMAC key must have at least 32 bytes")
        self.execute = execute
        self.begin = begin
        self.commit = commit
        self.rollback = rollback
        self.hmac_key = hmac_key

    def allow(self, source_ip: str) -> bool:
        if not isinstance(source_ip, str) or "%" in source_ip:
            raise ValueError("trusted source IP required")
        address = ipaddress.ip_address(source_ip)
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
            address = address.ipv4_mapped
        source_ref = "hmac256:" + hmac.new(self.hmac_key, address.packed, hashlib.sha256).hexdigest()
        settings = load("app_login_plan")["protection_issue_limit"]
        windows = settings["windows"]
        if (not isinstance(windows, list) or len(windows) != 2
                or [row.get("kind") for row in windows] != ["minute", "hour"]
                or any(type(row.get("max_attempts")) is not int or row["max_attempts"] < 1 for row in windows)):
            raise ValueError("unreviewed protection issue limit")
        retention_hours = settings["bucket_retention_hours"]
        if type(retention_hours) is not int or retention_hours < 2 or retention_hours > 24:
            raise ValueError("invalid rate bucket retention")
        transaction_id = self.begin()
        try:
            for window in windows:
                rows = _rows(self.execute(
                    """INSERT INTO service.app_protection_issue_bucket
                       (source_ref, window_kind, window_start, attempts, expires_at)
                       VALUES (:source_ref, :window_kind,
                               date_trunc(:window_kind, now()), 1,
                               date_trunc(:window_kind, now()) + CAST(:retention AS interval))
                       ON CONFLICT (source_ref, window_kind, window_start)
                       DO UPDATE SET attempts = service.app_protection_issue_bucket.attempts + 1
                       WHERE service.app_protection_issue_bucket.attempts < :max_attempts
                       RETURNING attempts""",
                    {
                        "source_ref": source_ref,
                        "window_kind": window["kind"],
                        "max_attempts": window["max_attempts"],
                        "retention": f"{retention_hours} hours",
                    }, transaction_id=transaction_id, formatted=True,
                ))
                if len(rows) != 1:
                    self.rollback(transaction_id)
                    return False
            self.commit(transaction_id)
            return True
        except Exception:
            self.rollback(transaction_id)
            raise
