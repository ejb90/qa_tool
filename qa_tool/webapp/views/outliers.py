"""Investigate unusual individual runs within one model/version cohort."""

from __future__ import annotations

from urllib.parse import urlencode

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from qa_tool.core.outliers import rank_outlier_runs, score_outlier_runs


def show_outlier_runs(runs: pd.DataFrame, metrics: list[str], *, complete_selection: bool = True) -> None:
    """Screen a complete selected cohort and link unusual runs to their artifacts."""
    st.subheader("Outlier Runs")
    st.caption(
        "Compare runs within the selected model and version. Scores use the median and median absolute "
        "deviation (MAD), so an extreme run has less influence on its own baseline. Both high and low values "
        "are screened. These are investigation candidates, not automatic regression failures."
    )
    if not complete_selection:
        st.warning("This cohort exceeds the analytical row limit. Narrow the shared date filters before scoring peers.")
        return
    if runs.empty:
        st.info("No runs match this model, version and shared date filters.")
        return
    if "modified" in runs:
        include_modified = st.checkbox("Include modified runs", value=False, key="outliers_modified")
        if not include_modified:
            runs = runs[~runs["modified"].fillna(False).astype(bool)]
    selected = st.multiselect(
        "Parameters to screen", metrics, default=metrics[:20], max_selections=20, key="outlier_metrics"
    )
    threshold = st.number_input("Absolute modified z-score threshold", min_value=0.1, value=3.5, step=0.5)
    minimum = st.number_input("Minimum valid runs per parameter", min_value=3, value=5, step=1)
    if runs.empty or not selected:
        st.info("Select parameters and a cohort with runs to screen.")
        return
    scores = score_outlier_runs(runs, selected, threshold=float(threshold), minimum_samples=int(minimum))
    ranked = rank_outlier_runs(scores)
    if ranked.empty:
        st.info("No model/version peers are available to score.")
        return
    st.write(
        f"{len(ranked):,} runs; {int((ranked.outlier_metrics > 0).sum())} with outlier metrics; "
        f"{int((ranked.review_metrics > 0).sum())} with zero-spread review candidates."
    )
    st.caption(
        "A score exactly at the threshold is not flagged. The minimum counts finite observations, including "
        "the run being screened. Nulls and infinities are excluded. No rows are changed or removed."
    )
    summaries = scores.drop_duplicates(["model", "version", "metric"])[
        ["model", "version", "metric", "peer_median", "peer_mad", "valid_peers"]
    ]
    if (summaries.valid_peers < minimum).any():
        st.warning("Some parameters have too few finite peer values; their observations are marked insufficient.")
    if (summaries.peer_mad == 0).any():
        st.info(
            "Some parameters have zero MAD. Values differing from the median are marked Review without a z-score; "
            "a small difference can also trigger review, so inspect its size in the original units."
        )
    with st.expander("Peer statistics and scoring method"):
        st.dataframe(summaries, hide_index=True, width="stretch")
        st.markdown(
            "`modified z = 0.67448975 * (value - peer median) / MAD`. "
            "The cutoff is a screening heuristic, not a probability or a multiple-testing correction. "
            "Compare like-for-like runs; mixed hardware or configurations can form separate valid populations. "
            "[Method reference](https://itl.nist.gov/div898/handbook/eda/section3/eda35h.htm)."
        )
    st.caption(
        "A run is included if ANY ONE selected parameter is an outlier or review candidate; "
        "it does not need to be unusual in multiple parameters. Runs are ranked by their most extreme score. "
        "Up to 20 parameters can be screened together."
    )
    only_suspects = st.checkbox("Show runs flagged in any parameter", value=True)
    shown = ranked[(ranked.outlier_metrics > 0) | (ranked.review_metrics > 0)] if only_suspects else ranked
    st.subheader("Ranked runs")
    if len(shown) > 500:
        st.caption("Showing the first 500 ranked runs; CSV downloads include the complete ranking.")
        shown = shown.head(500)
    if shown.empty:
        st.info("No outlier or zero-spread review candidates were found. This does not prove all runs are correct.")
    else:
        st.dataframe(shown.drop(columns="run_index"), hide_index=True, width="stretch")
        chosen = st.selectbox(
            "Inspect run",
            shown.run_index.tolist(),
            format_func=lambda index: str(ranked.set_index("run_index").loc[index, "uid"]),
        )
        details = scores[scores.run_index == chosen]
        st.dataframe(details.drop(columns="run_index"), hide_index=True, width="stretch")
        uid = str(details.iloc[0].uid)
        st.link_button("Open Run Detail", "?" + urlencode({"view": "run_detail", "run": uid}))

    st.subheader("Run-by-parameter outlier heatmap")
    display = shown.head(30) if not shown.empty else ranked.head(30)
    st.caption(
        "Showing up to 30 ranked runs. Colours show signed scores, capped at ±8; "
        "hover shows raw values and scores. Grey cells have no score. Review is separate from Outlier."
    )
    plotted = scores[scores.run_index.isin(display.run_index)]
    matrix = plotted.pivot(index="run_index", columns="metric", values="modified_z").reindex(
        index=display.run_index, columns=selected
    )
    labels = plotted.pivot(index="run_index", columns="metric", values="status").reindex(
        index=display.run_index, columns=selected
    )
    hover = (
        plotted.assign(
            detail=plotted.apply(
                lambda row: (
                    f"Value: {row['value']}<br>Median: {row['peer_median']}<br>"
                    f"MAD: {row['peer_mad']}<br>Finite peers: {row['valid_peers']}<br>Score: {row['modified_z']}"
                ),
                axis=1,
            )
        )
        .pivot(index="run_index", columns="metric", values="detail")
        .reindex(index=display.run_index, columns=selected)
    )
    fig = go.Figure(
        go.Heatmap(
            x=selected,
            y=display.uid.tolist(),
            z=matrix.clip(-8, 8).to_numpy(),
            zmin=-8,
            zmax=8,
            zmid=0,
            colorscale="RdBu_r",
            text=labels.to_numpy(),
            texttemplate="%{text}",
            customdata=hover.to_numpy(),
            hoverongaps=True,
            hovertemplate="UID: %{y}<br>Parameter: %{x}<br>%{text}<br>%{customdata}<extra></extra>",
            colorbar={"title": "Modified z"},
        )
    )
    unknown = matrix.isna().astype(float).where(matrix.isna())
    fig.add_trace(
        go.Heatmap(
            x=selected,
            y=display.uid.tolist(),
            z=unknown.to_numpy(),
            colorscale=[[0, "#64748b"], [1, "#64748b"]],
            showscale=False,
            text=labels.to_numpy(),
            texttemplate="%{text}",
            customdata=hover.to_numpy(),
            hoverongaps=False,
            hovertemplate="UID: %{y}<br>Parameter: %{x}<br>%{text}<br>%{customdata}<extra></extra>",
        )
    )
    fig.update_layout(
        height=max(320, min(1200, 38 * len(display) + 150)),
        yaxis_autorange="reversed",
        plot_bgcolor="#64748b",
        xaxis_title="Parameter",
        yaxis_title="Run UID",
    )
    st.plotly_chart(fig, width="stretch", key="outlier_heatmap")

    metric = st.selectbox("Distribution parameter", selected, key="outlier_distribution_metric")
    observations = scores[(scores.metric == metric) & scores.value.notna()]
    values = observations.value
    fig = go.Figure()
    if not values.empty:
        q1, median, q3 = values.quantile([0.25, 0.5, 0.75])
        spread = q3 - q1
        fig.add_trace(
            go.Box(
                q1=[q1],
                median=[median],
                q3=[q3],
                lowerfence=[values[values >= q1 - 1.5 * spread].min()],
                upperfence=[values[values <= q3 + 1.5 * spread].max()],
                name=metric,
            )
        )
        candidates = observations[observations.status.isin(["outlier", "review"])]
        candidates = (
            candidates.assign(severity=candidates.modified_z.abs())
            .sort_values("severity", ascending=False, na_position="last")
            .head(1000)
        )
        typical = observations[~observations.status.isin(["outlier", "review"])]
        if len(typical) > 2000:
            typical = typical.sample(2000, random_state=0)
        points = pd.concat([typical, candidates])
        for status, group in points.groupby("status"):
            color = {"outlier": "#ef4444", "review": "#f59e0b"}.get(status, "#60a5fa")
            fig.add_trace(
                go.Scatter(
                    x=[metric] * len(group),
                    y=group.value,
                    mode="markers",
                    name=status,
                    marker={"color": color, "size": 8},
                    customdata=group.uid,
                    hovertemplate="UID: %{customdata}<br>Value: %{y}<extra>" + status + "</extra>",
                )
            )
    st.caption(
        "Box statistics use every finite value. Points show up to 2,000 other observations and 1,000 "
        "outlier/review candidates in original units; CSV exports retain all observations. "
        "Box whiskers use the usual box-plot convention; highlighted candidates use the median/MAD rule."
    )
    st.plotly_chart(fig, width="stretch", key="outlier_distribution")
    st.download_button(
        "Download outlier scores CSV",
        scores.drop(columns="run_index").to_csv(index=False),
        file_name="outlier-scores.csv",
        mime="text/csv",
    )
    st.download_button(
        "Download ranked runs CSV",
        ranked.drop(columns="run_index").to_csv(index=False),
        file_name="outlier-runs.csv",
        mime="text/csv",
    )


def show_outlier_link(
    runs: pd.DataFrame,
    *,
    key: str,
    model: str | None = None,
    version: str | None = None,
) -> None:
    """Open outlier screening with an exact cohort selected from the current analysis."""
    if runs.empty:
        return
    st.markdown("**Inspect individual runs**")
    if model is not None:
        from qa_tool.webapp.heatmaps import version_order

        version = st.selectbox("Outlier version", version_order(runs["version"]), key=f"{key}_version")
    else:
        model = st.selectbox("Outlier model", sorted(runs["model"].dropna().astype(str).unique()), key=f"{key}_model")
    st.link_button(
        "Inspect outliers / box plots",
        "?"
        + urlencode(
            {
                "view": "outliers",
                "model": str(model),
                "version": str(version),
            }
        ),
    )
