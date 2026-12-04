"""B0 contracts and nonpersonal fixture preparation, with no personal export.

There is deliberately no database reader, logger, automatic research copy or
new activation switch here. Actual study admission belongs to the existing
data-use authority and needs the record-scoped hooks listed by this contract.
"""
from copy import deepcopy
from ..config_loader import load


def contract():
    return deepcopy(load("afa_research_contract"))


def participant_path_status():
    release = load("app_data_use_release_policy")
    return {"stage": "B0", "runtime_authority": release["version"],
            "collection": "OFF" if not release["research_runtime_enabled"] else "REQUIRES_STUDY_ADMISSION",
            "export": "OFF" if not release["research_export_enabled"] else "REQUIRES_SEPARATE_EXPORT_ADMISSION",
            "missing_activation_contracts": list(contract()["activation_requires"]),
            "automatic_personal_copy": False}


def nonpersonal_dataset(records, *, purpose, lineage, split_by_family=None):
    """Project declared nonpersonal fixtures to one purpose's minimal fields.

    This checks the supplied provenance; it does not certify that an untrusted
    caller told the truth about origin. Do not call it with service records.
    """
    spec = contract()
    if purpose not in spec["purpose_fields"]:
        raise ValueError("Unknown research purpose")
    if not lineage or any(item.get("origin") not in spec["nonpersonal_origins"] or not item.get("reference")
                          or item.get("personal_ancestor") is not False for item in lineage):
        raise PermissionError("Only documented nonpersonal lineage is supported")
    if any(item["origin"] == "permitted_public" and not item.get("permission_ref") for item in lineage):
        raise PermissionError("Public source permission provenance required")
    allow = set(spec["purpose_fields"][purpose])
    projected = []
    for record in records:
        if not record.get("case_ref") or not record.get("template_family"):
            raise ValueError("Stable case and template-family references required")
        if set(record) - allow:
            # Reject, rather than silently keeping a forbidden field in a
            # nested artifact or treating the larger source as purpose eligible.
            raise ValueError("Fields outside the purpose allowlist")
        row = deepcopy(record)
        if purpose == "R6_execution_followup" and row.get("execution_state") not in (
                "EXECUTED", "PARTIALLY_EXECUTED", "NOT_EXECUTED", "UNKNOWN"):
            raise ValueError("Plan acceptance is not an execution observation")
        projected.append(row)
    if split_by_family is not None:
        families = {r["template_family"] for r in projected}
        if not families <= split_by_family.keys() or any(v not in ("train", "calibration", "test") for v in split_by_family.values()):
            raise ValueError("Each template family needs one explicit split")
    return {"contract_version": spec["version"], "purpose": purpose, "lineage": deepcopy(lineage),
            "records": projected, "split_by_family": deepcopy(split_by_family),
            "evidence_level": "nonpersonal_fixture_not_observed_user_distribution",
            "independent_clinical_validation": False}
