"""Account-bound, evidence-preserving product candidates saved from Explore.

The repository is a disabled sandbox composition seam. It keeps a user's
explicit save list only; it does not accept skin observations, a product-fit
decision, purchase data, free text, ingredients, or a recommendation score.
"""

from __future__ import annotations

import json
import re
from typing import Any, Callable
from urllib.parse import parse_qsl, urlparse

from .app_account_access import AccountAccessService
from .app_account_postgres import PostgresAccountRepository, _rows
from .app_participant_context import require_server_participant_context
from .config_loader import load


CONTRACT_VERSION = "1.0.0"
_TOP_KEYS = {"version", "candidates"}
_CANDIDATE_KEYS = {
    "id", "title", "detail", "source", "evidence_status", "source_url", "provenance_hash",
}
_SOURCE = {"catalog", "web"}
_EVIDENCE = {"owner_verified", "automation_verified", "review_required"}
_HASH = re.compile(r"[A-Fa-f0-9]{64}\Z")
_SESSION_DIGEST = re.compile(r"[a-f0-9]{64}\Z")


def _source_url(value: str) -> str:
    parsed = urlparse(value)
    query = parse_qsl(parsed.query, keep_blank_values=True)
    policy = load('app_product_source_url')
    if policy.get('version') != '1.0.0' or policy.get('purpose') != 'public_product_identifier_queries_only':
        raise ValueError('exact product URL policy required')
    keys = {k for k, _ in query}
    permitted_product_query = len(keys) == len(query) and any(
        set(form['required']) <= keys <= set(form['required'] + form['optional'])
        and all(re.fullmatch(form['patterns'][k], v) for k, v in query)
        for form in policy['forms'])
    if (
        parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password
        or parsed.fragment or (query and not permitted_product_query)
    ):
        raise ValueError("invalid saved candidate source")
    return value


def validate_saved_candidates(value: object) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != _TOP_KEYS:
        raise ValueError("invalid saved candidates contract")
    if value.get("version") != CONTRACT_VERSION:
        raise ValueError("unsupported saved candidates contract version")
    candidates = value.get("candidates")
    if not isinstance(candidates, list) or len(candidates) > 60:
        raise ValueError("invalid saved candidates contract")

    ids: list[str] = []
    normalized: list[dict[str, str | None]] = []
    for item in candidates:
        if not isinstance(item, dict) or set(item) != _CANDIDATE_KEYS:
            raise ValueError("invalid saved candidate")
        if any(not isinstance(item[key], str) for key in ("id", "title", "detail", "source", "evidence_status")):
            raise ValueError("saved candidate fields must be strings")
        if not all(1 <= len(item[key]) <= 300 for key in ("id", "title", "detail")):
            raise ValueError("invalid saved candidate text")
        if item["source"] not in _SOURCE or item["evidence_status"] not in _EVIDENCE:
            raise ValueError("invalid saved candidate evidence")
        source_url = item["source_url"]
        provenance_hash = item["provenance_hash"]
        if (source_url is None) != (provenance_hash is None):
            raise ValueError("incomplete saved candidate provenance")
        if source_url is not None:
            if not isinstance(source_url, str) or not isinstance(provenance_hash, str):
                raise ValueError("invalid saved candidate provenance")
            _source_url(source_url)
            if not _HASH.fullmatch(provenance_hash):
                raise ValueError("invalid saved candidate provenance")
        if item["source"] == "web" and (
            source_url is None or provenance_hash is None or item["evidence_status"] != "review_required"
        ):
            raise ValueError("unverified internet candidate")
        ids.append(item["id"])
        normalized.append({key: item[key] for key in sorted(_CANDIDATE_KEYS)})
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate saved candidate")
    return {"version": CONTRACT_VERSION, "candidates": normalized}


SAVED_CANDIDATES_SQL = """SELECT revision,payload FROM service.app_saved_product_candidate
               WHERE account_ref=:account_ref"""


class PostgresSavedCandidatesRepository:
    def __init__(
        self,
        execute: Callable[..., dict[str, Any]],
        begin: Callable[[], str],
        commit: Callable[[str], None],
        rollback: Callable[[str], None],
        *,
        accounts: PostgresAccountRepository,
        access: AccountAccessService,
    ):
        self.execute = execute
        self.begin = begin
        self.commit = commit
        self.rollback = rollback
        self.accounts = accounts
        self.access = access

    def _account(self, participant: object) -> str:
        session = require_server_participant_context(participant)
        if self.access.requirement("catalog_browse", participant=session) != "available":
            raise ValueError("member access required")
        return self.accounts.account_for_participant(participant_id=session.participant_id)

    def read(self, *, participant: object,
             before_projection: Callable[[], None] | None = None,
             after_projection: Callable[[], None] | None = None) -> dict[str, Any]:
        guarded = before_projection is not None or after_projection is not None
        if guarded and (not callable(before_projection) or not callable(after_projection)):
            raise ValueError("trusted saved candidates projection guards required")
        account_ref = self._account(participant)
        value = self._read_for_account(account_ref)
        if guarded:
            # Bearer verification is outside a transaction: the verifier may
            # use another DB connection. No external IO while holding locks.
            before_projection()
            self._require_same_account(participant, account_ref)
            current = self._read_for_account(account_ref)
            self._require_same_account(participant, account_ref)
            after_projection()
            self._require_same_account(participant, account_ref)
            if current != value:
                raise ValueError("saved candidates revision conflict")
        return value

    def _require_same_account(self, participant: object, account_ref: str) -> None:
        try:
            current = self._account(participant)
        except (ValueError, PermissionError) as error:
            raise PermissionError("current saved candidates member required") from error
        if current != account_ref:
            raise PermissionError("current saved candidates account binding required")

    def _read_for_account(self, account_ref: str) -> dict[str, Any]:
        rows = _rows(self.execute(
            SAVED_CANDIDATES_SQL,
            {"account_ref": account_ref}, formatted=True,
        ))
        if not rows:
            return {"revision": 0, "candidates": {"version": CONTRACT_VERSION, "candidates": []}}
        if len(rows) != 1:
            raise RuntimeError("saved candidates integrity failure")
        payload = rows[0]["payload"]
        if isinstance(payload, str):
            payload = json.loads(payload)
        return {"revision": int(rows[0]["revision"]), "candidates": validate_saved_candidates(payload)}

    def save(self, *, participant: object, candidates: object, expected_revision: int,
             before_write: Callable[[], None] | None = None,
             before_commit: Callable[[], None] | None = None,
             expected_session_digest: str | None = None) -> dict[str, Any]:
        guarded = before_write is not None or before_commit is not None or expected_session_digest is not None
        if guarded and (not callable(before_write) or not callable(before_commit)
                or not isinstance(expected_session_digest, str)
                or not _SESSION_DIGEST.fullmatch(expected_session_digest)):
            raise ValueError("trusted saved candidates write authority required")
        if type(expected_revision) is not int or expected_revision < 0:
            raise ValueError("non-negative expected revision required")
        normalized = validate_saved_candidates(candidates)
        account_ref = self._account(participant)
        session = require_server_participant_context(participant)
        def member_contract():
            privacy = load("beta_privacy")
            return {"age_gate": privacy["age_gate"]["allowed_value"],
                    "terms": privacy["notices"]["service_terms"]["version"],
                    "privacy": privacy["notices"]["general_personal_information"]["version"]}
        contract = member_contract() if guarded else None
        def require_contract():
            if guarded:
                if member_contract() != contract:
                    raise RuntimeError("current exact saved candidates member contract required")
                before_commit()
        if guarded:
            # The bearer verifier can use a separate DB connection. Complete
            # it before starting the transaction or acquiring member locks.
            before_write()
            self._require_same_account(participant, account_ref)
            require_contract()
        transaction_id = self.begin()
        try:
            def lock_member():
                if not guarded:
                    return
                require_contract()
                rows = _rows(self.execute(
                    """SELECT service.lock_current_app_portfolio_member(
                           :account_ref,CAST(:participant_id AS uuid),:digest,:age_gate,:terms,:privacy) AS locked""",
                    {"account_ref": account_ref, "participant_id": session.participant_id,
                     "digest": expected_session_digest, **contract},
                    transaction_id=transaction_id, formatted=True,
                ))
                if len(rows) != 1 or rows[0].get("locked") is not True:
                    raise PermissionError("current saved candidates member write authority required")
            lock_member()
            self.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(:lock_key,0))",
                {"lock_key": f"saved-candidates:{account_ref}"}, transaction_id=transaction_id,
            )
            rows = _rows(self.execute(
                """SELECT revision FROM service.app_saved_product_candidate
                   WHERE account_ref=:account_ref FOR UPDATE""",
                {"account_ref": account_ref}, transaction_id=transaction_id, formatted=True,
            ))
            current = int(rows[0]["revision"]) if rows else 0
            if current != expected_revision:
                raise ValueError("saved candidates revision conflict")
            revision = current + 1
            lock_member()
            self.execute(
                """INSERT INTO service.app_saved_product_candidate(
                       account_ref,contract_version,revision,payload,updated_at)
                   VALUES(:account_ref,:version,:revision,CAST(:payload AS jsonb),now())
                   ON CONFLICT(account_ref) DO UPDATE SET
                       contract_version=EXCLUDED.contract_version,
                       revision=EXCLUDED.revision,
                       payload=EXCLUDED.payload,
                       updated_at=now()""",
                {
                    "account_ref": account_ref,
                    "version": CONTRACT_VERSION,
                    "revision": revision,
                    "payload": json.dumps(normalized, ensure_ascii=False, separators=(",", ":")),
                }, transaction_id=transaction_id,
            )
            lock_member()
            require_contract()
            self.commit(transaction_id)
            return {"revision": revision, "candidates": normalized}
        except Exception:
            self.rollback(transaction_id)
            raise
