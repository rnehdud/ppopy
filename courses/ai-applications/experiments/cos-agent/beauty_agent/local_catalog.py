"""Optional local CSV/JSON catalog overlay for offline Hydration testing.

Loads a developer-local export (e.g. Google Sheets CSV or JSON stored under an
ignored path like `outputs/`) without committing private catalog snapshots to Git.

Safety invariants:
- Products default to `status="unverified"` unless an explicit verification
  column marks them verified/approved AND both product_id and version are known.
- Missing fields remain unknown/omitted; never fabricates pH, concentrations,
  or label claims.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

_VERIFIED_VALUES = frozenset({"verified", "approved", "true", "1", "yes"})
_UNVERIFIED_MARKERS = ("충돌", "미확인", "확인필요", "확인 필요")


def _first_nonempty(row: dict[str, Any], keys: tuple[str, ...]) -> str | None:
    for key in keys:
        raw = row.get(key)
        if raw is None:
            continue
        text = str(raw).strip()
        if text:
            return text
    return None


def _is_explicitly_verified(row: dict[str, Any]) -> bool:
    for key in ("verification_status", "review_status", "status", "verified", "is_verified", "전성분 상태"):
        raw = row.get(key)
        if raw is None:
            continue
        if isinstance(raw, bool):
            return raw
        if str(raw).strip().lower() in _VERIFIED_VALUES:
            return True
    return False


def _has_unverified_marker(row: dict[str, Any]) -> bool:
    for key in ("버전확인상태", "전성분 상태", "단품 식별 상태"):
        raw = row.get(key)
        if raw is None:
            continue
        text = str(raw).strip()
        if any(marker in text for marker in _UNVERIFIED_MARKERS):
            return True
    return False


def _normalize_row(raw_row: dict[str, Any]) -> tuple[str, dict[str, Any]] | None:
    row = {str(k).lstrip("\ufeff").strip().lower(): v for k, v in raw_row.items() if k is not None}
    product_id = _first_nonempty(row, ("product_id", "id", "catalog_id", "제품 id"))
    if not product_id:
        return None

    version = _first_nonempty(row, ("version", "catalog_version", "record_version", "제품버전표기")) or "unknown"
    name = _first_nonempty(row, ("name", "product_name", "단품명", "원본 상품명"))
    brand = _first_nonempty(row, ("brand", "브랜드"))
    role = _first_nonempty(row, ("role", "category", "roles", "분류"))
    label_guidance = _first_nonempty(row, ("label_guidance", "usage_directions", "directions"))

    verified = (
        _is_explicitly_verified(row)
        and version.lower() != "unknown"
        and not _has_unverified_marker(row)
    )
    status = "verified" if verified else "unverified"
    evidence_ref = f"catalog:{product_id}@{version}"

    record: dict[str, Any] = {
        "product_id": product_id,
        "version": version,
        "status": status,
        "evidence_ref": evidence_ref,
    }
    if name is not None:
        record["name"] = name
    if brand is not None:
        record["brand"] = brand
    if role is not None:
        record["role"] = role
    if label_guidance is not None:
        record["label_guidance"] = label_guidance
    return product_id, record


class LocalCatalogOverlay:
    """Read-only lookup table built from a local CSV, JSON, or JSONL catalog export."""

    def __init__(self, records: dict[str, dict[str, Any]], *, source_name: str = "local_catalog") -> None:
        self._records = dict(records)
        self.source_name = source_name

    @classmethod
    def from_file(cls, path: Path | str) -> LocalCatalogOverlay:
        file_path = Path(path)
        if not file_path.is_file():
            raise FileNotFoundError(f"Local catalog file not found: {file_path}")

        suffix = file_path.suffix.lower()
        raw_rows: list[dict[str, Any]] = []

        if suffix == ".csv":
            with file_path.open("r", encoding="utf-8-sig", newline="") as handle:
                reader = csv.DictReader(handle)
                raw_rows = [dict(r) for r in reader]
        elif suffix == ".json":
            loaded = json.loads(file_path.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                raw_rows = [r for r in loaded if isinstance(r, dict)]
            elif isinstance(loaded, dict):
                if isinstance(loaded.get("products"), list):
                    raw_rows = [r for r in loaded["products"] if isinstance(r, dict)]
                else:
                    for key, val in loaded.items():
                        if isinstance(val, dict):
                            raw_rows.append({"product_id": key, **val})
        elif suffix == ".jsonl":
            for line in file_path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                item = json.loads(line)
                if isinstance(item, dict):
                    raw_rows.append(item)
        else:
            raise ValueError(f"Unsupported local catalog format: {suffix!r} (use .csv, .json, or .jsonl)")

        records: dict[str, dict[str, Any]] = {}
        for raw_row in raw_rows:
            normalized = _normalize_row(raw_row)
            if normalized is not None:
                pid, rec = normalized
                records[pid] = rec
        return cls(records, source_name=file_path.name)

    def __len__(self) -> int:
        return len(self._records)

    def get(self, product_id: str) -> dict[str, Any] | None:
        rec = self._records.get(product_id)
        return dict(rec) if rec is not None else None

    def enrich_product_evidence(
        self,
        product_id: str,
        fallback_record: dict[str, Any],
    ) -> tuple[dict[str, Any], str | None]:
        """Overlay local catalog fields onto a routine product record.

        Returns `(record, allowed_ref_or_none)`. Only explicitly verified records
        with a known version emit a `catalog:{id}@{version}` allowed reference.
        """
        overlay = self._records.get(product_id)
        if overlay is None:
            ref = (
                str(fallback_record["evidence_ref"])
                if fallback_record.get("status") == "verified" and fallback_record.get("evidence_ref")
                else None
            )
            return dict(fallback_record), ref

        merged = dict(fallback_record)
        merged["product_id"] = overlay["product_id"]
        merged["version"] = overlay["version"]
        merged["status"] = overlay["status"]
        merged["evidence_ref"] = overlay["evidence_ref"]
        if "name" in overlay:
            merged["name"] = overlay["name"]
        if "brand" in overlay:
            merged["brand"] = overlay["brand"]
        if "role" in overlay:
            merged["role"] = overlay["role"]
        if "label_guidance" in overlay:
            merged["label_guidance"] = overlay["label_guidance"]

        allowed_ref = overlay["evidence_ref"] if overlay["status"] == "verified" else None
        return merged, allowed_ref
