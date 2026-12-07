"""Policy-aware regression and evidence summaries for dashboard heatmaps."""

from __future__ import annotations

from dataclasses import replace

import pandas as pd

from qa_tool.core.comparisons import build_collection_metric_deltas
from qa_tool.core.gates import GatePolicy, evaluate_gate


def regression_cells(base: pd.DataFrame, test: pd.DataFrame, policy: GatePolicy) -> pd.DataFrame:
    """Evaluate each model/metric independently, retaining unknown and unmatched cells."""
    base_models = set(base["model"].dropna().astype(str))
    test_models = set(test["model"].dropna().astype(str))
    available = [
        metric
        for metric in policy.metric_names
        if metric in base
        and metric in test
        and all(
            pd.api.types.is_numeric_dtype(frame[metric]) and not pd.api.types.is_bool_dtype(frame[metric])
            for frame in (base, test)
        )
    ]
    comparison = build_collection_metric_deltas(base, "base", test, "test", available)
    rows = []
    for model in sorted(base_models | test_models):
        for metric, rule in policy.metrics:
            row = {
                "model": model,
                "metric": metric,
                "status": "unknown",
                "limit_used": -1.0,
                "label": "Unknown",
                "reason": "Parameter unavailable or no finite mean",
                "base_mean": None,
                "test_mean": None,
                "allowed_change": None,
                "regression_change": None,
            }
            if model not in base_models or model not in test_models:
                failed = policy.unmatched_models == "fail"
                row.update(
                    status="failed" if failed else "unknown",
                    limit_used=2.0 if failed else -1.0,
                    label="FAIL coverage" if failed else "Unknown",
                    reason="Model present on only one side",
                )
            elif metric in available:
                selected = comparison[(comparison["model"].astype(str) == model) & (comparison["metric"] == metric)]
                try:
                    result = evaluate_gate(
                        selected, replace(policy, metrics=((metric, rule),)), base_models={model}, test_models={model}
                    ).results[0]
                except ValueError as error:
                    row["reason"] = str(error)
                else:
                    ratio = (
                        result.regression_change / result.allowed_change
                        if result.allowed_change
                        else (0.0 if result.status == "passed" else float("inf"))
                    )
                    ratio_label = "zero limit exceeded" if ratio == float("inf") else f"{ratio:.2g}x limit"
                    row.update(
                        status=result.status,
                        limit_used=min(ratio, 2.0),
                        label=f"{'PASS' if result.status == 'passed' else 'FAIL'} {ratio_label}",
                        reason=result.reason,
                        base_mean=result.base_mean,
                        test_mean=result.test_mean,
                        allowed_change=result.allowed_change,
                        regression_change=result.regression_change,
                    )
            rows.append(row)
    return pd.DataFrame(rows)


def coverage_cells(runs: pd.DataFrame, metric: str | None = None) -> pd.DataFrame:
    """Count runs and finite metric observations without treating missing groups as zero-valued metrics."""
    rows = []
    for (model, version), group in runs.groupby(["model", "version"], observed=True):
        valid = len(group)
        if metric:
            values = pd.to_numeric(group[metric], errors="coerce")
            valid = int((values.notna() & values.abs().lt(float("inf"))).sum())
        rows.append({"model": str(model), "version": str(version), "runs": len(group), "valid": valid})
    return pd.DataFrame(rows)


def stability_cells(runs: pd.DataFrame, policy: GatePolicy, reference: str, minimum_samples: int) -> pd.DataFrame:
    """Summarize policy pass rates only where every rule has sufficient finite observations."""
    if minimum_samples < 1:
        raise ValueError("Minimum samples must be at least one")
    models = sorted(runs["model"].dropna().astype(str).unique())
    versions = runs["version"].dropna().astype(str).unique()
    base = runs[runs["version"].astype(str) == reference]
    rows = []
    for version in versions:
        test = runs[runs["version"].astype(str) == version]
        cells = regression_cells(base, test, policy)
        for model in models:
            selected = cells[cells["model"] == model] if not cells.empty else cells
            samples = []
            for frame in (base, test):
                group = frame[frame["model"].astype(str) == model]
                for metric in policy.metric_names:
                    values = (
                        pd.to_numeric(group[metric], errors="coerce") if metric in group else pd.Series(dtype=float)
                    )
                    samples.append(int((values.notna() & values.abs().lt(float("inf"))).sum()))
            count = min(samples)
            passed = int((selected["status"] == "passed").sum()) if not selected.empty else 0
            known = len(selected) == len(policy.metrics) and not (selected["status"] == "unknown").any()
            ready = count >= minimum_samples and known and version != reference
            rows.append(
                {
                    "model": model,
                    "version": version,
                    "pass_rate": 100 * passed / len(policy.metrics) if ready else None,
                    "passed": passed if ready else 0,
                    "rules": len(policy.metrics),
                    "minimum_valid_samples": count,
                    "reason": "Reference"
                    if version == reference
                    else ("Evaluated" if ready else "Insufficient evidence"),
                }
            )
    return pd.DataFrame(rows)
