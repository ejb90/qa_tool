"""Regression colours and stability summaries respect policy and evidence limits."""

from dataclasses import replace

import pandas as pd
import pytest

from qa_tool.core.gates import parse_gate_policy
from qa_tool.core.heatmaps import coverage_cells, regression_cells, stability_cells


def test_regression_cells_respect_direction_zero_limits_and_missing_data() -> None:
    """Boundary passes, improvements pass, invalid cells stay unknown and coverage follows policy."""
    policy = parse_gate_policy(
        {
            "schema_version": 1,
            "metrics": {
                "up": {"direction": "increase", "absolute_tolerance": 1},
                "down": {"direction": "decrease", "absolute_tolerance": 1},
                "zero": {"direction": "either", "absolute_tolerance": 0},
                "missing": {"direction": "either", "absolute_tolerance": 1},
                "version": {"direction": "either", "absolute_tolerance": 1},
                "invalid": {"direction": "either", "absolute_tolerance": 1},
            },
        }
    )
    base = pd.DataFrame(
        {"model": ["a", "base_only"], "up": [10, 10], "down": [10, 10], "zero": [0, 0], "invalid": [float("nan"), 1]}
    )
    test = pd.DataFrame({"model": ["a"], "up": [11], "down": [12], "zero": [1], "invalid": [1]})
    base["version"] = "v1"
    test["version"] = "v2"
    cells = regression_cells(base, test, policy).set_index(["model", "metric"])
    assert cells.loc[("a", "up"), "status"] == "passed"
    assert cells.loc[("a", "up"), "limit_used"] == 1
    assert cells.loc[("a", "down"), "limit_used"] == 0
    assert cells.loc[("a", "zero"), "status"] == "failed"
    assert "zero limit exceeded" in cells.loc[("a", "zero"), "label"]
    for metric in ["missing", "invalid", "version"]:
        assert cells.loc[("a", metric), "status"] == "unknown"
    assert cells.loc[("base_only", "up"), "status"] == "failed"
    ignored = regression_cells(base, test, replace(policy, unmatched_models="ignore"))
    assert set(ignored[ignored.model == "base_only"].status) == {"unknown"}


def test_coverage_and_stability_require_finite_samples_for_every_rule() -> None:
    """Sparse evidence cannot yield a robust-looking pass and the baseline is identified explicitly."""
    runs = pd.DataFrame(
        {
            "model": ["a"] * 6 + ["b"] * 2,
            "version": ["v1"] * 3 + ["v2"] * 3 + ["v1", "v2"],
            "score": [10, 10, 10, 10, 10, 10, 10, 10],
            "error": [1, 1, 1, 1, 2, 2, 1, float("inf")],
        }
    )
    coverage = coverage_cells(runs, "error").set_index(["model", "version"])
    assert coverage.loc[("b", "v2"), "runs"] == 1
    assert coverage.loc[("b", "v2"), "valid"] == 0
    policy = parse_gate_policy(
        {
            "schema_version": 1,
            "metrics": {
                "score": {"direction": "increase", "percentage_tolerance": 5},
                "error": {"direction": "increase", "percentage_tolerance": 5},
            },
        }
    )
    cells = stability_cells(runs, policy, "v1", 3).set_index(["model", "version"])
    assert cells.loc[("a", "v2"), "pass_rate"] == 50
    assert cells.loc[("a", "v2"), "minimum_valid_samples"] == 3
    assert pd.isna(cells.loc[("b", "v2"), "pass_rate"])
    assert cells.loc[("a", "v1"), "reason"] == "Reference"
    assert pd.isna(cells.loc[("a", "v1"), "pass_rate"])
    with pytest.raises(ValueError, match="at least one"):
        stability_cells(runs, policy, "v1", 0)
