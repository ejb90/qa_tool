"""Interactive regression, coverage, and model stability heatmaps."""

from __future__ import annotations

from typing import Any

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from packaging.version import InvalidVersion, Version

from qa_tool.core.gates import GatePolicy
from qa_tool.core.heatmaps import coverage_cells, regression_cells, stability_cells
from qa_tool.core.policies import policy_files, read_policy_revision
from qa_tool.webapp.sharing import shared_key


def version_order(values: pd.Series) -> list[str]:
    """Use semantic release ordering, with a stable fallback for arbitrary labels."""

    def order(value: str) -> tuple:
        try:
            return (0, Version(value))
        except InvalidVersion:
            return (1, value)

    return sorted(values.dropna().astype(str).unique(), key=order)


def select_heatmap_policy(settings: dict[str, Any], key: str) -> GatePolicy | None:
    """Select a shared policy revision without silently assuming tolerance defaults."""
    st.link_button("Set up or edit regression policy", "?view=regression_policies")
    root = settings.get("policies", {}).get("save_path", "qa_tool_policies")
    try:
        paths = policy_files(root)
        if not paths:
            st.info("Save a policy in Regression Policies to enable policy-based heatmaps.")
            return None
        chosen = st.selectbox(
            "Regression policy revision",
            [path.name for path in paths],
            key=shared_key(key, [path.name for path in paths]),
        )
        return read_policy_revision(root, chosen)
    except (OSError, ValueError) as error:
        st.warning(f"Could not load regression policy: {error}")
        return None


def regression_heatmap(cells: pd.DataFrame, metrics: list[str]) -> go.Figure:
    """Map regression change to its own tolerance, with explicit status text and unknown cells."""
    models = sorted(cells["model"].unique())
    index = pd.MultiIndex.from_product([models, metrics], names=["model", "metric"])
    ordered = cells.set_index(["model", "metric"]).reindex(index)
    shape = (len(models), len(metrics))
    hover = (
        ordered.apply(
            lambda row: (
                f"{row['reason']}<br>Base mean: {row['base_mean']}<br>Test mean: {row['test_mean']}"
                f"<br>Allowed change: {row['allowed_change']}<br>Regression change: {row['regression_change']}"
            ),
            axis=1,
        )
        .to_numpy()
        .reshape(shape)
    )
    fig = go.Figure(
        go.Heatmap(
            x=metrics,
            y=models,
            z=ordered["limit_used"].to_numpy().reshape(shape),
            text=ordered["label"].to_numpy().reshape(shape),
            texttemplate="%{text}",
            customdata=hover,
            hovertemplate="Model: %{y}<br>Parameter: %{x}<br>%{text}<br>%{customdata}<extra></extra>",
            zmin=-1,
            zmax=2,
            colorscale=[
                [0, "#64748b"],
                [1 / 3, "#15803d"],
                [2 / 3, "#facc15"],
                [2 / 3 + 0.000001, "#ef4444"],
                [1, "#991b1b"],
            ],
            colorbar={"title": "Limit used", "tickvals": [-1, 0, 1, 2], "ticktext": ["Unknown", "0x", "1x", "2x+"]},
        )
    )
    fig.update_layout(
        title="Regression by model and parameter",
        height=max(320, min(1100, 38 * len(models) + 150)),
        xaxis_title="Parameter",
        yaxis_title="Model",
        yaxis_autorange="reversed",
    )
    return fig


def show_regression_heatmap(base: pd.DataFrame, test: pd.DataFrame, policy: GatePolicy, key: str) -> None:
    """Show policy-normalized results, including absent or invalid observations."""
    cells = regression_cells(base, test, policy)
    if cells.empty:
        st.info("No models are available for the heatmap.")
        return
    st.caption(
        "Colour uses regression change divided by allowed change: 1x is the passing boundary. "
        "Values above 2x share the darkest red. Hover for exact values. "
        "Grey means unknown; missing models fail when the policy requires them. Zero limits are handled explicitly."
    )
    st.plotly_chart(regression_heatmap(cells, policy.metric_names), key=key, width="stretch")


def show_comparison_heatmap(
    base: pd.DataFrame, test: pd.DataFrame, settings: dict[str, Any], key: str, *, complete_selection: bool = True
) -> None:
    """Add policy selection and a regression matrix to an existing comparison page."""
    st.subheader("Regression heatmap")
    if not complete_selection:
        st.info("Narrow the shared filters below the analytical row limit to evaluate a complete selection.")
        return
    policy = select_heatmap_policy(settings, f"{key}_policy")
    if policy:
        show_regression_heatmap(base, test, policy, f"{key}_chart")


def show_model_evidence(
    runs: pd.DataFrame, settings: dict[str, Any], metrics: list[str], key: str, *, complete_selection: bool = True
) -> None:
    """Compare evidence coverage and policy stability across models and releases."""
    with st.expander("Model coverage and stability", expanded=False):
        if not complete_selection:
            st.info("Narrow the shared filters below the analytical row limit to show complete coverage and stability.")
            return
        if runs.empty:
            st.info("No runs match the current filters.")
            return
        mode = st.radio(
            "Heatmap",
            ["Coverage", "Policy stability"],
            horizontal=True,
            key=shared_key(f"{key}_mode", ["Coverage", "Policy stability"]),
        )
        versions = version_order(runs["version"])
        shown_versions = st.multiselect(
            "Versions to display",
            versions,
            default=versions[-20:],
            max_selections=50,
            key=shared_key(f"{key}_versions", versions, kind="multi"),
        )
        if not shown_versions:
            st.info("Choose at least one version to display.")
            return
        shown = runs[runs["version"].astype(str).isin(shown_versions)]
        models = sorted(runs["model"].dropna().astype(str).unique())
        if not models:
            st.info("No models are available in this selection.")
            return
        if mode == "Coverage":
            metric = st.selectbox(
                "Count", ["All runs", *metrics], key=shared_key(f"{key}_metric", ["All runs", *metrics])
            )
            cells = coverage_cells(shown, None if metric == "All runs" else metric)
            matrix = (
                cells.pivot(index="model", columns="version", values="valid")
                .reindex(index=models, columns=shown_versions)
                .fillna(0)
            )
            text = matrix.map(lambda count: str(int(count)))
            fig = go.Figure(
                go.Heatmap(
                    x=shown_versions,
                    y=models,
                    z=matrix.to_numpy(),
                    text=text.to_numpy(),
                    texttemplate="%{text}",
                    colorscale="Blues",
                    zmin=0,
                    hovertemplate="Model: %{y}<br>Version: %{x}<br>Valid observations: %{z}<extra></extra>",
                    colorbar={"title": "Count"},
                )
            )
            st.caption("Counts show available evidence, not quality. Metric counts exclude null and non-finite values.")
        else:
            policy = select_heatmap_policy(settings, f"{key}_policy")
            if policy is None:
                return
            reference = st.selectbox("Reference version", versions, key=shared_key(f"{key}_reference", versions))
            minimum = st.number_input(
                "Minimum valid runs per model, version and parameter",
                min_value=1,
                value=3,
                step=1,
                key=shared_key(f"{key}_minimum", kind="number", minimum=1),
            )
            cells = stability_cells(
                runs[runs["version"].astype(str).isin([reference, *shown_versions])], policy, reference, int(minimum)
            )
            cells = cells[cells["version"].isin(shown_versions)]
            matrix = cells.pivot(index="model", columns="version", values="pass_rate").reindex(
                index=models, columns=shown_versions
            )
            labels = (
                cells.assign(
                    label=cells.apply(
                        lambda row: (
                            row["reason"] if pd.isna(row["pass_rate"]) else f"{row['passed']}/{row['rules']} pass"
                        ),
                        axis=1,
                    )
                )
                .pivot(index="model", columns="version", values="label")
                .reindex(index=models, columns=shown_versions)
            )
            evidence = (
                cells.assign(
                    detail=cells.apply(
                        lambda row: f"{row['reason']}; minimum finite samples: {row['minimum_valid_samples']}", axis=1
                    )
                )
                .pivot(index="model", columns="version", values="detail")
                .reindex(index=models, columns=shown_versions)
            )
            fig = go.Figure(
                go.Heatmap(
                    x=shown_versions,
                    y=models,
                    z=matrix.astype(float).fillna(-1).to_numpy(),
                    text=labels.fillna("Insufficient evidence").to_numpy(),
                    texttemplate="%{text}",
                    customdata=evidence.fillna("No runs in reference or displayed versions").to_numpy(),
                    zmin=-1,
                    zmax=100,
                    colorscale=[[0, "#64748b"], [1 / 101, "#b91c1c"], [0.5, "#facc15"], [1, "#15803d"]],
                    hovertemplate="Model: %{y}<br>Version: %{x}<br>%{text}<br>%{customdata}<extra></extra>",
                    colorbar={"title": "Rules passing (%)", "tickvals": [0, 50, 100]},
                )
            )
            st.caption(
                "Each cell is the fraction of policy rules passing against the fixed reference version. "
                "Grey means reference or insufficient evidence. Every parameter on both sides must meet "
                "the minimum sample count. This measures policy stability, not overall model correctness."
            )
        fig.update_layout(
            height=max(320, min(1100, 38 * len(models) + 150)),
            xaxis_title="Version",
            yaxis_title="Model",
            yaxis_autorange="reversed",
        )
        st.plotly_chart(fig, key=f"{key}_chart", width="stretch")
        st.download_button(
            "Download heatmap data CSV",
            cells.to_csv(index=False),
            file_name=f"{key}_heatmap.csv",
            mime="text/csv",
            key=f"{key}_download",
        )
