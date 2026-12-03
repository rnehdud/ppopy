from copy import deepcopy
import pytest
from skin_engine.dev_afa.v5_research import nonpersonal_dataset, participant_path_status

LINEAGE = [{"origin": "synthetic_no_personal_lineage", "reference": "hand-authored-logic-fixture-1", "personal_ancestor": False}]


def test_E15_E18_nonpersonal_work_independent_of_participant_OFF():
    out = nonpersonal_dataset([{"case_ref": "a", "template_family": "one", "question_ref": "q", "response_state": "unknown"}],
                              purpose="R1_question_burden", lineage=LINEAGE, split_by_family={"one": "test"})
    assert out["independent_clinical_validation"] is False
    assert participant_path_status()["collection"] == "OFF" and participant_path_status()["export"] == "OFF"


@pytest.mark.parametrize("origin", ["personal", "pseudonymous", "personal_derived", "unknown"])
def test_E16_E17_personal_or_derived_fixture_cannot_use_nonpersonal_path(origin):
    lineage = deepcopy(LINEAGE); lineage[0]["origin"] = origin
    with pytest.raises(PermissionError):
        nonpersonal_dataset([], purpose="R1_question_burden", lineage=lineage)


def test_E14_E16_one_purpose_does_not_authorize_other_fields():
    with pytest.raises(ValueError, match="allowlist"):
        nonpersonal_dataset([{"case_ref": "a", "template_family": "one", "placements": ["NOW"]}],
                            purpose="R1_question_burden", lineage=LINEAGE)


def test_E09_acceptance_is_not_execution():
    with pytest.raises(ValueError, match="execution"):
        nonpersonal_dataset([{"case_ref": "a", "template_family": "one", "execution_state": "ACCEPTED"}],
                            purpose="R6_execution_followup", lineage=LINEAGE)


def test_E18_family_split_required_and_public_permission_not_inferred():
    with pytest.raises(ValueError, match="split"):
        nonpersonal_dataset([{"case_ref": "a", "template_family": "one"}], purpose="R1_question_burden", lineage=LINEAGE, split_by_family={})
    with pytest.raises(PermissionError, match="permission"):
        nonpersonal_dataset([], purpose="R1_question_burden", lineage=[{**LINEAGE[0], "origin": "permitted_public"}])
