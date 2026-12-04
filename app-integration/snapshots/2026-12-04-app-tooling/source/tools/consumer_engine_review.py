"""Local frozen engine/catalog review, never historical or deployed provenance.

No intake is hashed or persisted. Static imports overapproximate dependencies;
dynamic imports, Python packages and interpreter versions need release review.
The expected manifest digest must come from a separately retained review record.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re

from tools.app_regression_impact import runtime_dependency_closure, _module_path
from tools.python_source_facts import python_source_facts

ROOT = Path(__file__).resolve().parents[1]
CONFIG = "skin_engine/config/consumer_engine_review.json"


def _bytes(value: object) -> bytes:
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True,
                          separators=(",", ":"), allow_nan=False).encode()
    except (ValueError, TypeError, RecursionError) as exc:
        raise ValueError("review requires finite JSON") from exc


def _file(root: Path, relative: str) -> Path:
    if not isinstance(relative, str):
        raise ValueError("review requires project-relative sources")
    path = Path(relative)
    if path.is_absolute() or ".." in path.parts:
        raise ValueError("review requires project-relative sources")
    candidate = root / path
    if any(p.is_symlink() for p in [candidate, *candidate.parents] if p != root.parent):
        raise ValueError("symlink review source rejected")
    if not candidate.is_file() or root not in candidate.resolve().parents:
        raise ValueError("missing review source")
    return candidate


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result: raise ValueError("duplicate review JSON field")
        result[key] = value
    return result


def _read(path: Path) -> dict:
    value = json.loads(path.read_text(), object_pairs_hook=_unique,
                       parse_constant=lambda _: (_ for _ in ()).throw(ValueError("nonfinite review JSON")))
    if not isinstance(value, dict): raise ValueError("review JSON object required")
    return value


def _config(root: Path) -> dict:
    config = _read(_file(root, CONFIG))
    if config["runtime_enabled"] is not False or config["scope"] != "synthetic_local_review_only":
        raise PermissionError("review is not an enabled runtime")
    return config


def capture_review(catalog: object, *, root: Path = ROOT) -> dict:
    """Freeze current disk sources and exact supplied catalog; no SKU promotion."""
    root = root.resolve(); config = _config(root)
    if not isinstance(catalog, dict) or not isinstance(catalog.get("products"), list):
        raise ValueError("explicit catalog object required")
    catalog_bytes = _bytes(catalog)
    if not 0 < len(catalog_bytes) <= config["max_catalog_bytes"]:
        raise ValueError("catalog review size exceeded")
    impact = _read(_file(root, "skin_engine/config/app_regression_impact.json"))
    modules = runtime_dependency_closure(config["entrypoints"], root=root)
    if any(m.startswith(prefix) for m in modules for prefix in impact["forbidden_runtime_module_prefixes"]):
        raise ValueError("research dependency in consumer review")
    sources = set(config["required_files"])
    for module in modules:
        path = _module_path(module, root)
        if path is None: raise ValueError("missing consumer module")
        relative = str(path.relative_to(root)); _file(root, relative); sources.add(relative)
        for name in python_source_facts(path).literal_config_loads:
            relative = "skin_engine/config/" + name + ".json"
            _file(root, relative); sources.add(relative)
    value = {"version":config["version"], "scope":config["scope"], "runtime_enabled":False,
             "source_sha256":{s:hashlib.sha256(_file(root, s).read_bytes()).hexdigest() for s in sorted(sources)},
             "catalog_sha256":hashlib.sha256(catalog_bytes).hexdigest(),
             "catalog_schema_version":catalog.get("schema_version"), "static_modules":modules}
    if len(_bytes(value)) > config["max_manifest_bytes"]: raise ValueError("manifest review size exceeded")
    return value


def review_digest(manifest: object) -> str:
    return hashlib.sha256(_bytes(manifest)).hexdigest()


def verify_review(manifest: object, catalog: object, *, expected_digest: str, root: Path = ROOT) -> None:
    if not isinstance(expected_digest, str) or re.fullmatch(r"[0-9a-f]{64}", expected_digest) is None:
        raise ValueError("independent reviewed digest required")
    if review_digest(manifest) != expected_digest:
        raise ValueError("review manifest changed")
    if capture_review(catalog, root=root) != manifest:
        raise ValueError("reviewed engine/config/catalog changed")


def analyze_reviewed_synthetic(request: object, catalog: object, manifest: object, *, expected_digest: str) -> dict:
    """Same-run followup: guard the actual local engine before/after computation.

Does not change consumer DTO or persistent result crypto context. A pre/post
    check is not a deployment filesystem lock or execution attestation: Python
    modules may already be cached. A cold frozen process and package provenance
    remain release requirements. Runtime wiring remains separate.
"""
    if not isinstance(request, dict) or request.get("deployment_context") != "synthetic_test":
        raise PermissionError("synthetic review request required")
    verify_review(manifest, catalog, expected_digest=expected_digest)
    from skin_engine.config_loader import load
    from skin_engine.consumer_api import analyze_care_request
    from skin_engine.consumer_care_delivery import validate_consumer_care_delivery
    for relative in manifest["source_sha256"]:
        if relative.startswith("skin_engine/config/") and relative.endswith(".json"):
            name = Path(relative).stem
            if _bytes(load(name)) != _bytes(_read(_file(ROOT, relative))):
                raise ValueError("loaded config differs from reviewed disk")
    response = analyze_care_request(request, catalog=catalog)
    validate_consumer_care_delivery(response["result"])
    verify_review(manifest, catalog, expected_digest=expected_digest)
    return {"review_sha256":expected_digest, "execution_attested":False, "response":response}
