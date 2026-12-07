"""Robust scores distinguish extreme observations, tied peers, and missing evidence."""

import pandas as pd
import pytest

from qa_tool.core.outliers import MODIFIED_Z_SCALE, rank_outlier_runs, score_outlier_runs


def cohort(values: list[float | None]) -> pd.DataFrame:
    """Create a cohort with stable row identities."""
    return pd.DataFrame(
        {
            "uid": [f"run-{index}" for index in range(len(values))],
            "model": ["a"] * len(values),
            "version": ["v1"] * len(values),
            "score": values,
        }
    )


def test_outlier_scoring_is_robust_and_groups_model_version_peers() -> None:
    """Extreme values cannot shift the baseline to another model's typical scale."""
    runs = cohort([9, 10, 10, 11, 100])
    other = cohort([99, 100, 100, 101, 102]).assign(model="b", uid=lambda frame: "b-" + frame.uid)
    later = cohort([999, 1000, 1000, 1001, 1002]).assign(version="v2", uid=lambda frame: "v2-" + frame.uid)
    scores = score_outlier_runs(pd.concat([runs, other, later]), ["score"])
    flagged = scores[scores.status == "outlier"]
    assert flagged.uid.tolist() == ["run-4"]
    assert flagged.iloc[0].peer_median == 10
    assert flagged.iloc[0].peer_mad == 1
    assert flagged.iloc[0].modified_z == pytest.approx(MODIFIED_Z_SCALE * 90)
    assert rank_outlier_runs(scores).iloc[0].uid == "run-4"


def test_missing_values_tied_peers_and_small_samples_are_not_normal_scores() -> None:
    """Finite peer counts exclude invalid values and zero MAD never creates fake severity."""
    scores = score_outlier_runs(cohort([10, 10, 10, 10, 100, None, float("inf")]), ["score"])
    assert set(scores.valid_peers) == {5}
    assert scores.iloc[4].status == "review"
    assert scores.iloc[4].delta == 90
    assert pd.isna(scores.iloc[4].modified_z)
    assert scores.iloc[0].status == "tied"
    assert scores.iloc[5].status == "missing"
    assert scores.iloc[6].status == "missing"
    small = score_outlier_runs(cohort([0, 1, 100, None]), ["score"])
    assert small.status.tolist() == ["insufficient", "insufficient", "insufficient", "missing"]


def test_multiple_metrics_and_threshold_boundary() -> None:
    """Ranks count distinct affected parameters and the exact cutoff stays unflagged."""
    runs = cohort([9, 10, 10, 11, 100]).assign(error=[0.9, 1, 1, 1.1, -100])
    scores = score_outlier_runs(runs, ["score", "error"])
    ranked = rank_outlier_runs(scores)
    assert ranked.iloc[0].outlier_metrics == 2
    assert set(ranked.iloc[0].flagged_parameters.split(", ")) == {"score", "error"}
    cutoff = score_outlier_runs(cohort([-1, 0, 0, 1, 2]), ["score"], threshold=MODIFIED_Z_SCALE * 2)
    assert cutoff.iloc[-1].status == "typical"
    assert score_outlier_runs(cohort([0, 0, 0, 1, 5]), ["score"]).percentage_delta.isna().all()


@pytest.mark.parametrize("threshold", [0, -1, float("nan"), float("inf")])
def test_outlier_threshold_must_be_finite_and_positive(threshold: float) -> None:
    """Reject invalid scoring controls before examining data."""
    with pytest.raises(ValueError, match="threshold"):
        score_outlier_runs(cohort([1, 2, 3]), ["score"], threshold=threshold)


def test_one_unusual_parameter_is_enough_even_when_others_are_typical() -> None:
    """Screening uses any selected metric, never a requirement for multiple flags."""
    runs = cohort([9, 10, 10, 11, 100]).assign(other=[9, 10, 11, 12, 10])
    ranked = rank_outlier_runs(score_outlier_runs(runs, ["score", "other"]))
    suspect = ranked[ranked.uid == "run-4"].iloc[0]
    assert suspect.outlier_metrics == 1
    assert suspect.flagged_parameters == "score"
    assert ranked[ranked.outlier_metrics > 0].uid.tolist() == ["run-4"]
