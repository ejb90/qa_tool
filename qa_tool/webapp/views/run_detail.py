"""QA dashboard module for run detail."""

from __future__ import annotations

from typing import Any

import pandas as pd
import streamlit as st
from packaging.version import Version

from qa_tool.core.artifacts import ArtifactLimits
from qa_tool.webapp.artifacts import run_display_name, run_option_match_index, show_run_artifacts


def show_run_detail(
    filtered: pd.DataFrame,
    settings: dict[str, Any],
    *,
    allow_unsafe_pickle: bool = False,
) -> None:
    """Handle show run detail."""
    if filtered.empty:
        st.info("No runs match the current filters.")
        return

    if st.query_params.get("run"):
        st.caption("Opened the exact linked UID independently of shared filters and recent-run limits.")
        st.link_button("Browse filtered runs", "?view=run_detail")

    run_options = filtered.sort_values(
        ["model", "version", "name"],
        key=lambda column: column.map(Version) if column.name == "version" else column,
    ).reset_index(drop=True)
    pasted_id = st.text_input("Paste run UID or name", value=st.query_params.get("run", ""))
    matched_index = run_option_match_index(run_options, pasted_id)
    if pasted_id and matched_index is None:
        st.warning("No run matched that UID or name in the current filters.")

    selected_index = st.selectbox(
        "Run",
        run_options.index,
        index=matched_index or 0,
        format_func=lambda index: run_display_name(run_options.loc[index]),
    )
    selected_run = run_options.loc[selected_index]

    st.subheader("Results")
    details = selected_run.to_frame(name="value").reset_index().rename(columns={"index": "field"})
    details["value"] = details["value"].map(lambda value: "" if value is None else str(value))
    st.dataframe(details, use_container_width=True, hide_index=True)

    show_run_artifacts(
        selected_run,
        settings["database"].get("artifact_root", ""),
        allow_unsafe_pickle=allow_unsafe_pickle,
        limits=ArtifactLimits.from_mapping(settings.get("artifacts")),
    )
