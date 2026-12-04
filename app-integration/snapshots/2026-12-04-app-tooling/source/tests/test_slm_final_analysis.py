import pytest

from tools.slm_final_analysis import AXES, family_metrics, paired_metrics, percentile, summarize


def row(case, model, status, family=None, kind="single"):
    return dict(case_id=case, model=model, family_id=family or case, pair_kind=kind,
                delivery=status, semantic=status, joint=status,
                **dict.fromkeys(AXES, status), generation_seconds=4,
                generation_tokens=100, prompt_tokens=1000, finish_reason="stop",
                delivery_flags=[], delivery_error=None)


def test_failures_and_reviews_stay_in_denominator():
    rows = [row("a", "base", "pass"), row("b", "base", "fail"), row("c", "base", "review")]
    result = summarize(rows)
    assert result["joint"] == {"pass": 1, "fail": 1, "review": 1, "pass_rate": 1 / 3}


def test_paired_estimate_and_family_clusters():
    rows = [row(c, g, "pass" if g == "step32" else "fail", "family1", "sensitivity")
            for c in ("a", "b") for g in ("base", "step32")]
    result = paired_metrics(rows, resamples=20)
    assert result["cases"] == 2 and result["families"] == 1
    assert result["metrics"]["joint"]["delta_percentage_points"] == 100
    assert result["metrics"]["joint"]["ci95_percentage_points"] == [100, 100]
    assert family_metrics(rows)["step32"]["sensitivity"]["all_pass"] == 1


def test_paired_delta_is_case_weighted_with_unequal_clusters():
    rows = [row(c, g, "pass" if g == "step32" else "fail", "pair")
            for c in ("a", "b") for g in ("base", "step32")]
    rows += [row("c", g, "pass") for g in ("base", "step32")]
    result = paired_metrics(rows, resamples=100)
    assert result["metrics"]["joint"]["delta_percentage_points"] == pytest.approx(200 / 3)
    assert result == paired_metrics(rows, resamples=100)


@pytest.mark.parametrize("rows", [
    [row("a", "base", "pass")],
    [row("a", "base", "pass"), row("a", "base", "fail"), row("a", "step32", "pass")],
    [row("a", "base", "pass", "one"), row("a", "step32", "pass", "two")],
])
def test_missing_duplicate_or_unpaired_rows_are_not_silently_dropped(rows):
    with pytest.raises(ValueError):
        paired_metrics(rows, resamples=2)


def test_partial_contrast_rejected_and_percentile_interpolates():
    with pytest.raises(ValueError):
        family_metrics([row("a", "base", "pass", kind="invariance")])
    assert percentile([1, 3], .5) == 2
