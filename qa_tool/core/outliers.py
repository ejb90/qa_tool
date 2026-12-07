"""Robust, within-cohort screening for unusual scalar run metrics."""

from __future__ import annotations

import math

import pandas as pd

MODIFIED_Z_SCALE = 0.6744897501960817


def score_outlier_runs(
    runs: pd.DataFrame, metrics: list[str], *, threshold: float = 3.5, minimum_samples: int = 5
) -> pd.DataFrame:
    """Score finite observations against their model/version median and MAD.

    Tied distributions have no meaningful standardized distance: departures
    from their median are review candidates, not scored statistical outliers.
    Missing data and undersampled metrics never count as normal observations.
    """
    if not math.isfinite(threshold) or threshold <= 0:
        raise ValueError("Outlier threshold must be positive and finite")
    if minimum_samples < 3:
        raise ValueError("At least three finite observations are required")
    missing = set(metrics) - set(runs.columns)
    if missing:
        raise ValueError("Unavailable metrics: " + ", ".join(sorted(missing)))
    frame = runs.reset_index(drop=True).copy()
    frame["_run_index"] = range(len(frame))
    rows = []
    for (model, version), group in frame.groupby(["model", "version"], observed=True):
        for metric in dict.fromkeys(metrics):
            values = pd.to_numeric(group[metric], errors="coerce")
            finite = values.notna() & values.abs().lt(float("inf"))
            valid = values[finite]
            count = len(valid)
            median = float(valid.median()) if count else None
            mad = float((valid - median).abs().median()) if count else None
            observations = values.where(finite).astype(float)
            score = pd.Series(float("nan"), index=group.index)
            status = pd.Series("missing", index=group.index)
            if count < minimum_samples:
                status.loc[finite] = "insufficient"
            elif not math.isfinite(median) or not math.isfinite(mad):
                status.loc[finite] = "unscorable"
            elif mad == 0:
                status.loc[finite] = "tied"
                status.loc[finite & observations.ne(median)] = "review"
            else:
                score.loc[finite] = MODIFIED_Z_SCALE * ((observations.loc[finite] - median) / mad)
                status.loc[finite] = "typical"
                status.loc[finite & score.abs().gt(threshold)] = "outlier"
            delta = observations - median if median is not None else observations * float("nan")
            rows.append(
                pd.DataFrame(
                    {
                        "run_index": group["_run_index"],
                        "uid": group["uid"].astype(str),
                        "model": str(model),
                        "version": str(version),
                        "metric": metric,
                        "value": observations,
                        "peer_median": median,
                        "peer_mad": mad,
                        "valid_peers": count,
                        "delta": delta,
                        "percentage_delta": 100 * delta / abs(median) if median else float("nan"),
                        "modified_z": score,
                        "status": status,
                    }
                )
            )
    scores = pd.concat(rows, ignore_index=True) if rows else pd.DataFrame()
    if not scores.empty:
        for column in ("value", "peer_median", "peer_mad", "delta", "percentage_delta", "modified_z"):
            scores[column] = pd.to_numeric(scores[column], errors="coerce").astype(float)
    return scores


def rank_outlier_runs(scores: pd.DataFrame) -> pd.DataFrame:
    """Rank by the most extreme parameter score, with flag counts as tie-breakers."""
    if scores.empty:
        return pd.DataFrame()
    values = scores.assign(
        outlier=scores.status.eq("outlier"),
        review=scores.status.eq("review"),
        abs_z=scores.modified_z.abs(),
    )
    groups = values.groupby("run_index", sort=False)
    ranked = groups.agg(
        uid=("uid", "first"),
        model=("model", "first"),
        version=("version", "first"),
        outlier_metrics=("outlier", "sum"),
        review_metrics=("review", "sum"),
        max_abs_z=("abs_z", "max"),
        scored_metrics=("modified_z", "count"),
        total_metrics=("metric", "size"),
    )
    for status, column in (("outlier", "flagged_parameters"), ("review", "review_parameters")):
        names = values[values.status == status].groupby("run_index")["metric"].agg(", ".join)
        ranked[column] = names.reindex(ranked.index).fillna("")
    ranked["unscored_metrics"] = ranked.total_metrics - ranked.scored_metrics
    return (
        ranked.drop(columns="total_metrics")
        .reset_index()
        .sort_values(
            ["max_abs_z", "outlier_metrics", "review_metrics", "uid"],
            ascending=[False, False, False, True],
            na_position="last",
        )
        .reset_index(drop=True)
    )
