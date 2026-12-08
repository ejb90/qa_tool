"""QA dashboard module for compare run."""

from __future__ import annotations

from typing import Any

import pandas as pd
import streamlit as st
from packaging.version import Version

from qa_tool.core.artifacts import ArtifactLimits
from qa_tool.webapp.artifacts import (
    compare_run_parquet_pairs,
    first_local_artifact_path,
    run_display_name,
    run_option_match_index,
    show_compare_run_artifacts,
)
from qa_tool.webapp.compare import build_run_scalar_comparison
from qa_tool.webapp.exports import show_comparison_archive_controls
from qa_tool.webapp.sharing import shared_key
from qa_tool.webapp.styling import select_comparison_color_scheme, styled_comparison_table


def show_compare_run(
    filtered: pd.DataFrame,
    settings: dict[str, Any],
    metrics: list[str],
    plot_height: int,
) -> None:
    """Handle show compare run."""
    if filtered.empty:
        st.info("No runs match the current filters.")
        return
    if len(filtered) < 2:
        st.info("At least two runs are needed for a comparison.")
        return

    run_options = filtered.sort_values(
        ["model", "version", "name"],
        key=lambda column: column.map(Version) if column.name == "version" else column,
    ).reset_index(drop=True)
    selector_columns = st.columns(2)
    top_pasted_id = selector_columns[0].text_input(
        "Paste top run UID or name", value="", key=shared_key("compare_run_top_text", kind="text")
    )
    bottom_pasted_id = selector_columns[1].text_input(
        "Paste bottom run UID or name", value="", key=shared_key("compare_run_bottom_text", kind="text")
    )
    top_matched_index = run_option_match_index(run_options, top_pasted_id)
    bottom_matched_index = run_option_match_index(run_options, bottom_pasted_id)
    if top_pasted_id and top_matched_index is None:
        selector_columns[0].warning("No run matched that UID or name in the current filters.")
    if bottom_pasted_id and bottom_matched_index is None:
        selector_columns[1].warning("No run matched that UID or name in the current filters.")
    top_index = selector_columns[0].selectbox(
        "Top run",
        run_options["uid"].tolist(),
        index=top_matched_index or 0,
        format_func=lambda uid: run_display_name(run_options[run_options["uid"] == uid].iloc[0]),
        key=shared_key("compare_run_top", run_options["uid"].tolist()),
    )
    bottom_index = selector_columns[1].selectbox(
        "Bottom run",
        run_options["uid"].tolist(),
        index=bottom_matched_index if bottom_matched_index is not None else 1,
        format_func=lambda uid: run_display_name(run_options[run_options["uid"] == uid].iloc[0]),
        key=shared_key("compare_run_bottom", run_options["uid"].tolist()),
    )
    top_run = run_options[run_options["uid"] == top_index].iloc[0]
    bottom_run = run_options[run_options["uid"] == bottom_index].iloc[0]
    if top_run["uid"] == bottom_run["uid"]:
        st.info("Choose two different runs.")
        return

    st.subheader("Scalar Comparison")
    color_scheme = select_comparison_color_scheme("compare_run_color_scheme")
    scalar_comparison = build_run_scalar_comparison(top_run, bottom_run, metrics)
    st.dataframe(
        styled_comparison_table(scalar_comparison, settings, color_scheme),
        use_container_width=True,
        hide_index=True,
    )

    artifact_root = settings["database"].get("artifact_root", "")
    artifact_limits = ArtifactLimits.from_mapping(settings.get("artifacts"))
    if compare_run_parquet_pairs(top_run, bottom_run, artifact_root, artifact_limits):
        st.subheader("Artifact Time Series")
        show_compare_run_artifacts(top_run, bottom_run, artifact_root, plot_height, artifact_limits)

    show_comparison_archive_controls(
        settings=settings,
        comparison_type="runs",
        base_label=str(top_run["uid"]),
        test_label=str(bottom_run["uid"]),
        base_runs=top_run.to_frame().T,
        test_runs=bottom_run.to_frame().T,
        comparison=scalar_comparison,
        metrics=metrics,
        key="compare_run_archive",
        parameters={"orientation": "bottom_minus_top"},
        artifact_paths={
            str(run["uid"]): artifact_path
            for run in (top_run, bottom_run)
            if (artifact_path := first_local_artifact_path(run, artifact_root)) is not None
        },
    )
