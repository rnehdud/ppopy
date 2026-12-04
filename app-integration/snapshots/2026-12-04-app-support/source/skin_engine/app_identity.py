"""Sandbox identity assertion and atomic binding proof.

The real provider adapters must validate tokens or OTPs server-side, then pass
only this normalized assertion. This module cannot validate raw provider tokens
and does not enable any public login route.
"""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
import sqlite3
from types import MappingProxyType

from .config_loader import load


# The shape is intentionally opaque. Real adapters must derive these values
# with the server-keyed HMAC required by app_login_plan, not a plain hash of an
# email address or provider subject.
_REF = re.compile(r"sha256:[0-9a-f]{64}\Z")
_FIELDS = {
    "contract_version", "provider", "environment", "provider_subject_ref",
    "verification_source", "server_verified", "verified_at",
}
_SERVER_IDENTITY_CONTEXT_ISSUER = object()


def _ref(value: str, field: str) -> str:
    if not isinstance(value, str) or not _REF.fullmatch(value):
        raise ValueError(f"{field} must be an opaque sha256 reference")
    return value


def _utc_text(value: object) -> str:
    if not isinstance(value, str) or not value.endswith("Z"):
        raise ValueError("verified_at must be RFC3339 UTC")
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError as exc:
        raise ValueError("verified_at must be RFC3339 UTC") from exc
    if parsed.tzinfo is None or parsed.utcoffset() != timedelta(0):
        raise ValueError("verified_at must be UTC")
    return parsed.astimezone(timezone.utc).isoformat()


def validate_server_identity(value: object) -> dict:
    """Validate normalized metadata after an external server verifier succeeds."""
    if not isinstance(value, dict) or set(value) != _FIELDS:
        raise ValueError("invalid identity assertion fields")
    contract = load("app_login_plan")["identity_assertion_contract"]
    if contract.get("provider_subject_ref_derivation") != "server_keyed_hmac_sha256":
        raise ValueError("unsupported provider subject reference derivation")
    provider = value["provider"]
    sources = contract["verification_source"]
    if value["contract_version"] != contract["version"]:
        raise ValueError("unsupported identity assertion contract")
    if provider not in sources:
        raise ValueError("unsupported identity provider")
    if value["environment"] != contract["environment"]:
        raise ValueError("unsupported identity environment")
    if value["server_verified"] is not True:
        raise ValueError("server verification required")
    if value["verification_source"] != sources[provider]:
        raise ValueError("provider verification source mismatch")
    result = dict(value)
    result["provider_subject_ref"] = _ref(value["provider_subject_ref"], "provider_subject_ref")
    _utc_text(value["verified_at"])
    return result


class ServerIdentityContext:
    """Non-JSON capability issued only after a server identity check.

    Future provider adapters own credential verification and may call the
    private issuer below only after that succeeds. Request JSON cannot create
    this capability by setting ``server_verified`` itself.
    """

    __slots__ = ("_assertion",)

    def __init__(self, assertion: object, *, _issuer: object = None):
        if _issuer is not _SERVER_IDENTITY_CONTEXT_ISSUER:
            raise TypeError("ServerIdentityContext must be issued by a server verifier")
        object.__setattr__(
            self,
            "_assertion",
            MappingProxyType(validate_server_identity(assertion)),
        )

    @property
    def provider(self) -> str:
        return self._assertion["provider"]

    @property
    def verified_at(self) -> datetime:
        """Return the server verifier timestamp as an aware UTC datetime."""
        value = self._assertion["verified_at"]
        return datetime.fromisoformat(value[:-1] + "+00:00").astimezone(timezone.utc)

    def _normalized_assertion(self) -> dict:
        """Return a copy for the internal persistence repository boundary."""
        return dict(self._assertion)

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError("ServerIdentityContext is immutable")


def _issue_server_identity_context(assertion: object) -> ServerIdentityContext:
    """Issue after external server verification; this does not verify tokens."""
    return ServerIdentityContext(
        assertion,
        _issuer=_SERVER_IDENTITY_CONTEXT_ISSUER,
    )


def require_server_identity_context(value: object) -> ServerIdentityContext:
    if type(value) is not ServerIdentityContext:
        raise ValueError("server-verified identity context required")
    return value


class IdentityBindingStore:
    """Local transactional proof; a future PostgreSQL adapter owns production use."""

    def __init__(self, path: str | Path):
        self.path = Path(path)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        conn.row_factory = sqlite3.Row
        return conn

    def initialize(self) -> None:
        with closing(self._connect()) as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS app_account(
                account_ref TEXT PRIMARY KEY,
                state TEXT NOT NULL CHECK(state IN ('ACTIVE','WITHDRAWN'))
            )""")
            conn.execute("""CREATE TABLE IF NOT EXISTS app_auth_binding(
                provider TEXT NOT NULL,
                provider_subject_ref TEXT NOT NULL,
                account_ref TEXT NOT NULL REFERENCES app_account(account_ref),
                PRIMARY KEY(provider, provider_subject_ref)
            )""")

    def resolve_signup(self, assertion: object, *, new_account_ref: str) -> dict:
        """Create once or return the existing identity; never merge by account/email."""
        identity = validate_server_identity(assertion)
        _ref(new_account_ref, "new_account_ref")
        with closing(self._connect()) as conn:
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("BEGIN IMMEDIATE")
            try:
                existing = conn.execute(
                    "SELECT account_ref FROM app_auth_binding WHERE provider=? AND provider_subject_ref=?",
                    (identity["provider"], identity["provider_subject_ref"]),
                ).fetchone()
                if existing is not None:
                    account = conn.execute("SELECT state FROM app_account WHERE account_ref=?", (existing["account_ref"],)).fetchone()
                    if account is None or account["state"] != "ACTIVE":
                        raise ValueError("account is not active")
                    conn.commit()
                    return {"account_ref": existing["account_ref"], "created": False}
                if conn.execute("SELECT 1 FROM app_account WHERE account_ref=?", (new_account_ref,)).fetchone():
                    raise ValueError("explicit reauthentication required to link another provider")
                conn.execute("INSERT INTO app_account VALUES(?,'ACTIVE')", (new_account_ref,))
                conn.execute("INSERT INTO app_auth_binding VALUES(?,?,?)", (
                    identity["provider"], identity["provider_subject_ref"], new_account_ref,
                ))
                conn.commit()
                return {"account_ref": new_account_ref, "created": True}
            except Exception:
                conn.rollback()
                raise

    def link_provider(self, assertion: object, *, account_ref: str,
                      account_reauthenticated: bool) -> dict:
        """Explicit account linking path; matching email alone never calls this."""
        identity = validate_server_identity(assertion)
        _ref(account_ref, "account_ref")
        if account_reauthenticated is not True:
            raise ValueError("account reauthentication required")
        with closing(self._connect()) as conn:
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("BEGIN IMMEDIATE")
            try:
                account = conn.execute("SELECT state FROM app_account WHERE account_ref=?", (account_ref,)).fetchone()
                if account is None or account["state"] != "ACTIVE":
                    raise ValueError("active account required")
                existing = conn.execute(
                    "SELECT account_ref FROM app_auth_binding WHERE provider=? AND provider_subject_ref=?",
                    (identity["provider"], identity["provider_subject_ref"]),
                ).fetchone()
                if existing is not None and existing["account_ref"] != account_ref:
                    raise ValueError("identity already bound to another account")
                conn.execute("INSERT OR IGNORE INTO app_auth_binding VALUES(?,?,?)", (
                    identity["provider"], identity["provider_subject_ref"], account_ref,
                ))
                conn.commit()
                return {"account_ref": account_ref, "linked": existing is None}
            except Exception:
                conn.rollback()
                raise
