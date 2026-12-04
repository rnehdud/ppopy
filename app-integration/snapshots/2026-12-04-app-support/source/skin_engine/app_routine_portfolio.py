"""Versioned, account-bound non-sensitive cosmetics/routine portfolio.

The repository is a disabled sandbox composition seam. A future HTTP adapter
must first authenticate the bearer session and pass a ServerParticipantContext.
No route, credential, database role or production switch is enabled here.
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
from .app_weekly_schedule import validate_weekly_plan


CONTRACT_VERSION = "1.2.0"
MAX_PORTFOLIO_PRODUCTS = 40
LEGACY_CONTRACT_VERSIONS = {"1.0.0", "1.1.0"}
_SESSION_DIGEST = re.compile(r"[0-9a-f]{64}\Z")
_TOP_KEYS = {"version", "products", "periods"}
_V10_PRODUCT_KEYS = {
    "id", "brand", "name", "option", "evidence_status", "match_source",
    "frequency",
}
_V11_PRODUCT_KEYS = _V10_PRODUCT_KEYS | {"depletion_status"}
_PRODUCT_KEYS = _V11_PRODUCT_KEYS | {"source_url", "provenance_hash"}
_EVIDENCE = {"owner_verified", "automation_verified", "review_required", "fixture_only"}
_SOURCE = {"catalog", "public_web", "manual"}
_FREQUENCY = {str(value) for value in range(8)} | {
    "unknown", "user_does_not_remember", "user_refused",
}
_DEPLETION_STATUS = {"not_tracking", "enough", "running_low", "empty"}
_PROVENANCE_HASH = re.compile(r"[A-Fa-f0-9]{64}\Z")


def _source_url(value: str) -> str:
    parsed = urlparse(value)
    query = parse_qsl(parsed.query, keep_blank_values=True)
    permitted_product_query = (
        len(query) == 1
        and query[0][0] == "goodsNo"
        and re.fullmatch(r"[A-Za-z0-9_-]{3,128}", query[0][1]) is not None
    )
    if (
        parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password
        or parsed.fragment or (query and not permitted_product_query) or len(value) > 2048
    ):
        raise ValueError("invalid portfolio product provenance")
    return value


def validate_portfolio(value: object) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != (_TOP_KEYS | ({"weekly_plans","morning_water_only"} if value.get("version")=="1.3.0" else set())):
        raise ValueError("invalid portfolio contract")
    version = value.get("version")
    if not isinstance(version, str) or version not in {*LEGACY_CONTRACT_VERSIONS, CONTRACT_VERSION, "1.3.0"}:
        raise ValueError("unsupported portfolio contract version")
    products = value.get("products")
    periods = value.get("periods")
    if not isinstance(products, list) or len(products) > MAX_PORTFOLIO_PRODUCTS or not isinstance(periods, dict):
        raise ValueError("invalid portfolio contract")
    if set(periods) != {"am", "pm"}:
        raise ValueError("invalid routine periods")

    ids: list[str] = []
    normalized_products: list[dict[str, str | None]] = []
    for item in products:
        expected_keys = (
            _V10_PRODUCT_KEYS if version == "1.0.0"
            else _V11_PRODUCT_KEYS if version == "1.1.0"
            else _PRODUCT_KEYS | ({"category"} if version == "1.3.0" else set())
        )
        if not isinstance(item, dict) or set(item) != expected_keys:
            raise ValueError("invalid portfolio product")
        if any(not isinstance(item[key], str) for key in _V10_PRODUCT_KEYS):
            raise ValueError("portfolio product fields must be strings")
        if not 1 <= len(item["id"]) <= 300:
            raise ValueError("invalid portfolio product id")
        if any(len(item[key]) > 300 for key in ("brand", "name", "option")):
            raise ValueError("portfolio product text too long")
        if item["evidence_status"] not in _EVIDENCE or item["match_source"] not in _SOURCE:
            raise ValueError("invalid portfolio product evidence")
        if item["frequency"] not in _FREQUENCY:
            raise ValueError("invalid portfolio frequency")
        if version != "1.0.0" and item["depletion_status"] not in _DEPLETION_STATUS:
            raise ValueError("invalid portfolio depletion status")
        source_url = item["source_url"] if version in (CONTRACT_VERSION,"1.3.0") else None
        provenance_hash = item["provenance_hash"] if version in (CONTRACT_VERSION,"1.3.0") else None
        if (source_url is None) != (provenance_hash is None):
            raise ValueError("incomplete portfolio product provenance")
        if source_url is not None:
            if not isinstance(source_url, str) or not isinstance(provenance_hash, str):
                raise ValueError("invalid portfolio product provenance")
            _source_url(source_url)
            if not _PROVENANCE_HASH.fullmatch(provenance_hash):
                raise ValueError("invalid portfolio product provenance")
        if item["match_source"] == "manual" and source_url is not None:
            raise ValueError("manual portfolio product cannot carry provenance")
        if item["match_source"] == "public_web" and (
            source_url is None or provenance_hash is None or item["evidence_status"] != "review_required"
        ):
            raise ValueError("unverified internet portfolio product")
        ids.append(item["id"])
        normalized = {key: item[key] for key in sorted(_V10_PRODUCT_KEYS)}
        normalized["depletion_status"] = (
            item["depletion_status"] if version != "1.0.0" else "not_tracking"
        )
        normalized["source_url"] = source_url
        normalized["provenance_hash"] = provenance_hash
        if version == "1.3.0":
            category=item['category']
            if category is not None and category not in {'cleanser','toner','serum','moisturizer','spot','sunscreen'}:
                raise ValueError('invalid portfolio category')
            normalized['category']=category
        normalized_products.append(normalized)
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate portfolio product")

    normalized_periods: dict[str, list[str]] = {}
    for period in ("am", "pm"):
        ordered = periods[period]
        if (
            not isinstance(ordered, list)
            or any(not isinstance(item, str) for item in ordered)
            or len(ordered) != len(set(ordered))
            or any(item not in ids for item in ordered)
        ):
            raise ValueError("invalid routine order")
        normalized_periods[period] = list(ordered)
    plans={}
    if version == "1.3.0":
        if type(value["morning_water_only"]) is not bool:raise ValueError("invalid morning cleansing plan")
        if not isinstance(value['weekly_plans'],dict) or set(value['weekly_plans'])-set(ids):
            raise ValueError('invalid portfolio weekly plans')
        plans={key:validate_weekly_plan(plan) for key,plan in value['weekly_plans'].items()}
        for key,plan in plans.items():
            for period in ('am','pm'):
                if plan[period] and key not in normalized_periods[period]:
                    raise ValueError('weekly plan outside registered routine')
    return {
        **({'weekly_plans':plans,'morning_water_only':value['morning_water_only']} if version == "1.3.0" else {}),
        "version": "1.3.0" if version == "1.3.0" else CONTRACT_VERSION,
        "products": normalized_products,
        "periods": normalized_periods,
    }


# Hash the stored JSONB representation in PostgreSQL on both reads. This is
# internal to equality checks; the app's normalized portfolio hash is separate.
PORTFOLIO_SQL_HASH = "encode(sha256(convert_to(payload::text,'UTF8')),'hex')"

LOCKED_PORTFOLIO_STAMP = "SELECT * FROM service.locked_review_portfolio_stamp(:account)"
PORTFOLIO_STAMP = f"SELECT contract_version,revision,{PORTFOLIO_SQL_HASH} AS fingerprint FROM service.app_routine_portfolio WHERE account_ref=:account"
PORTFOLIO_SNAPSHOT = f"SELECT contract_version,revision,payload,{PORTFOLIO_SQL_HASH} AS fingerprint FROM service.app_routine_portfolio WHERE account_ref=:account"


PORTFOLIO_PUBLIC_STAMP = f"SELECT revision,{PORTFOLIO_SQL_HASH} AS fingerprint FROM service.app_routine_portfolio WHERE account_ref=:account_ref"
PORTFOLIO_PUBLIC_SNAPSHOT = f"""SELECT revision,payload,{PORTFOLIO_SQL_HASH} AS fingerprint FROM service.app_routine_portfolio
               WHERE account_ref=:account_ref"""


class PostgresRoutinePortfolioRepository:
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
             before_projection: Callable[[], None] | None = None) -> dict[str, Any]:
        if before_projection is not None and not callable(before_projection):
            raise ValueError("trusted portfolio projection guard required")
        account_ref = self._account(participant)
        value, fingerprint = self._read_for_account(account_ref)
        if before_projection is not None:
            before_projection()
            self._require_same_account(participant, account_ref)
            rows = _rows(self.execute(
                PORTFOLIO_PUBLIC_STAMP,
                {"account_ref": account_ref}, formatted=True,
            ))
            expected = [] if fingerprint is None else [{"revision": value["revision"], "fingerprint": fingerprint}]
            self._require_same_account(participant, account_ref)
            if rows != expected:
                raise ValueError("portfolio revision conflict")
        return value

    def _require_same_account(self, participant: object, account_ref: str) -> None:
        try:
            current = self._account(participant)
        except (ValueError, PermissionError) as error:
            raise PermissionError("current portfolio member required") from error
        if current != account_ref:
            raise PermissionError("current portfolio account binding required")

    def _read_for_account(self, account_ref: str) -> tuple[dict[str, Any], str | None]:
        rows = _rows(self.execute(
            PORTFOLIO_PUBLIC_SNAPSHOT,
            {"account_ref": account_ref}, formatted=True,
        ))
        if not rows:
            return {"revision": 0, "portfolio": {"version": CONTRACT_VERSION, "products": [], "periods": {"am": [], "pm": []}}}, None
        if len(rows) != 1:
            raise RuntimeError("portfolio integrity failure")
        payload = rows[0]["payload"]
        if isinstance(payload, str):
            payload = json.loads(payload)
        return {"revision": int(rows[0]["revision"]), "portfolio": validate_portfolio(payload)}, rows[0]["fingerprint"]

    def save(
        self,
        *,
        participant: object,
        portfolio: object,
        expected_revision: int,
        before_write: Callable[[], None] | None = None,
        before_commit: Callable[[], None] | None = None,
        expected_session_digest: str | None = None,
    ) -> dict[str, Any]:
        guarded = before_write is not None or expected_session_digest is not None or before_commit is not None
        if guarded and (not callable(before_write) or not callable(before_commit)
                or not isinstance(expected_session_digest, str) or not _SESSION_DIGEST.fullmatch(expected_session_digest)):
            raise ValueError("trusted portfolio write authority required")
        if type(expected_revision) is not int or expected_revision < 0:
            raise ValueError("non-negative expected revision required")
        normalized = validate_portfolio(portfolio)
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
                    raise RuntimeError("current exact portfolio member contract required")
                before_commit()
        if guarded:
            before_write()  # External verifier runs before any DB transaction/lock.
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
                    raise PermissionError("current portfolio member write authority required")
            lock_member()
            self.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(:lock_key,0))",
                {"lock_key": f"portfolio:{account_ref}"}, transaction_id=transaction_id,
            )
            rows = _rows(self.execute(
                """SELECT revision,payload FROM service.app_routine_portfolio
                   WHERE account_ref=:account_ref FOR UPDATE""",
                {"account_ref": account_ref}, transaction_id=transaction_id, formatted=True,
            ))
            current = int(rows[0]["revision"]) if rows else 0
            if current != expected_revision:
                raise ValueError("portfolio revision conflict")
            if normalized['version'] != '1.3.0' and rows and 'payload' in rows[0]:
                prior=rows[0]['payload']
                if isinstance(prior,str):prior=json.loads(prior)
                normalized=preserve_weekly_plans(normalized,prior)
            revision = current + 1
            lock_member()
            self.execute(
                """INSERT INTO service.app_routine_portfolio(
                       account_ref,contract_version,revision,payload,updated_at)
                   VALUES(:account_ref,:version,:revision,CAST(:payload AS jsonb),now())
                   ON CONFLICT(account_ref) DO UPDATE SET
                       contract_version=EXCLUDED.contract_version,
                       revision=EXCLUDED.revision,
                       payload=EXCLUDED.payload,
                       updated_at=now()""",
                {
                    "account_ref": account_ref,
                    "version": normalized["version"],
                    "revision": revision,
                    "payload": json.dumps(normalized, ensure_ascii=False, separators=(",", ":")),
                },
                transaction_id=transaction_id,
            )
            lock_member()
            require_contract()
            self.commit(transaction_id)
            return {"revision": revision, "portfolio": normalized}
        except Exception:
            self.rollback(transaction_id)
            raise


def preserve_weekly_plans(incoming, previous):
    """Legacy whole-document writes retain plans for unchanged registered periods.

    Editing a scheduled product's AM/PM membership requires a capable client.
    Removing a held product explicitly removes its plan as well.
    """
    if incoming['version']=='1.3.0' or previous.get('version')!='1.3.0':return incoming
    previous=validate_portfolio(previous)
    from copy import deepcopy
    result=deepcopy(incoming)
    ids={p['id'] for p in result['products']}
    plans={key:plan for key,plan in previous['weekly_plans'].items() if key in ids}
    for key,plan in plans.items():
        for period in ('am','pm'):
            if (key in incoming['periods'][period]) != (key in previous['periods'][period]):
                raise ValueError('weekly plan requires current app')
    prior_products={p['id']:p for p in previous['products']}
    for product in result['products']:
        prior=prior_products.get(product['id'])
        same=prior is not None and all(prior[k]==product[k] for k in ('brand','name','option'))
        if not same and product['id'] in plans:raise ValueError('weekly plan requires current app')
        product['category']=prior['category'] if same else None
    result.update(version='1.3.0',weekly_plans=plans,morning_water_only=previous['morning_water_only'])
    return validate_portfolio(result)


def legacy_portfolio_envelope(envelope):
    from copy import deepcopy
    result=deepcopy(envelope)
    portfolio=result['portfolio']
    if portfolio['version']=='1.3.0':
        portfolio['version']='1.2.0'
        portfolio.pop('weekly_plans',None)
        portfolio.pop('morning_water_only',None)
        for product in portfolio['products']:product.pop('category',None)
    return result
