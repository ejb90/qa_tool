"""Revision-aware cached reads for activity dashboard tabs."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from qa_tool.core.activity import (
    RecentOptions,
    RecentOverview,
    TrendOptions,
    TrendOverview,
    recent_overview,
    trend_overview,
    window_start,
)
from qa_tool.webapp.data import DatabaseRevision, RunSchema, _connect


@st.cache_data(show_spinner=False, max_entries=8)
def load_recent_activity(
    revision: DatabaseRevision,
    generation: int,
    schema: RunSchema,
    options: RecentOptions,
    metrics: tuple[str, ...],
    now: pd.Timestamp,
    limit: int,
) -> RecentOverview:
    """Bind recent runs and their complete peer groups to the current database revision."""
    del generation
    with _connect(revision.resolved_path) as connection:
        return recent_overview(
            connection,
            dict(schema.sources),
            list(metrics),
            cutoff=window_start(now, options.days),
            now=now,
            limit=limit,
            include_modified=options.include_modified,
        )


@st.cache_data(show_spinner=False, max_entries=8)
def load_trend_activity(
    revision: DatabaseRevision,
    generation: int,
    schema: RunSchema,
    options: TrendOptions,
    now: pd.Timestamp,
) -> TrendOverview:
    """Keep exact aggregate trends independent of the analytical detailed-row limit."""
    del generation
    with _connect(revision.resolved_path) as connection:
        return trend_overview(
            connection, dict(schema.sources), options, cutoff=window_start(now, options.days), now=now
        )
