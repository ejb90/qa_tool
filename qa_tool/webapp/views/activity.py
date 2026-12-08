"""Recent-data and resource-usage dashboard views."""

from __future__ import annotations

from dataclasses import replace
from typing import Any
from urllib.parse import urlencode

import pandas as pd
import plotly.express as px
import streamlit as st

from qa_tool.core.activity import RecentOptions, TrendOptions
from qa_tool.core.outliers import rank_outlier_runs, score_outlier_runs
from qa_tool.webapp.activity import load_recent_activity, load_trend_activity
from qa_tool.webapp.data import DatabaseRevision, RunSchema


def _run_links(uid: str, model: str, version: str) -> None:
    st.link_button("Open Run Detail", "?" + urlencode({"view": "run_detail", "run": uid}))
    st.link_button(
        "Inspect model/version outliers and box plots",
        "?"
        + urlencode(
            {
                "view": "outliers",
                "model": model,
                "version": version,
            }
        ),
    )


def show_whats_new(
    settings: dict[str, Any],
    revision: DatabaseRevision,
    generation: int,
    schema: RunSchema,
    limit: int,
    *,
    now: pd.Timestamp | None = None,
) -> None:
    """Show recent run timestamps and candidates assessed against complete historical peers."""
    st.subheader("What's New")
    now = now if now is not None else pd.Timestamp.now(tz="UTC").floor("min")
    try:
        options = RecentOptions.from_mapping(settings.get("whats_new", {}))
        metrics = options.metrics or schema.metrics
        missing = sorted(set(metrics) - set(schema.metrics))
        if missing:
            raise ValueError("Unavailable numeric whats_new.metrics: " + ", ".join(missing))
        data = load_recent_activity(revision, generation, schema, options, tuple(metrics), now, limit)
    except (OSError, ValueError, OverflowError) as error:
        st.error(f"Could not load recent activity: {error}")
        return
    st.caption(
        f"Past {options.days} days by run timestamp, ending {now.isoformat()}. "
        "This is the run date, not the ingestion date. Set the window in [whats_new].days."
    )
    cards = st.columns(3)
    for card, key, title in zip(
        cards, ["runs", "models", "versions"], ["Recent runs", "Active models", "Active versions"], strict=True
    ):
        card.metric(title, int(data.summary[key]))
    if not data.summary["runs"]:
        st.info("No runs have timestamps in this window.")
        return
    st.plotly_chart(px.bar(data.daily, x="day", y="runs", title="Recent runs by day"), width="stretch")
    with st.expander("Recent model/version coverage"):
        st.dataframe(data.cohorts.head(500), hide_index=True, width="stretch")
        if len(data.cohorts) > 500:
            st.caption("Showing the first 500 cohorts by recent run count.")
    st.subheader("Recent unusual runs")
    st.caption(
        f"Any one parameter can flag a run. Uses an absolute modified z-score above {options.threshold:g} "
        f"and at least {options.minimum_samples} finite observations per parameter. "
        "Peers include all available dates within the same model and version. "
        + ("Modified runs are included." if options.include_modified else "Modified runs are excluded from screening.")
    )
    if data.peers is None:
        st.warning(
            f"Outlier overview was not computed: {data.summary['runs']:,} recent runs and "
            f"{data.peer_count:,} historical peers exceed the {limit:,}-row analytical limit. "
            "Use Outlier Runs for an individual model/version, or configure a narrower recent window."
        )
    elif not metrics or data.peers.empty:
        st.info("No numeric parameters or eligible model/version peers are available for screening.")
    else:
        scores = score_outlier_runs(
            data.peers, list(metrics), threshold=options.threshold, minimum_samples=options.minimum_samples
        )
        ranked = rank_outlier_runs(scores)
        if not ranked.empty:
            recent_indices = data.peers.index[data.peers["_is_recent"].fillna(False)].tolist()
            ranked = ranked[ranked.run_index.isin(recent_indices)]
            suspects = ranked[(ranked.outlier_metrics > 0) | (ranked.review_metrics > 0)]
            st.write(
                f"{len(ranked):,} eligible recent runs screened; "
                f"{int((ranked.outlier_metrics > 0).sum())} with outliers; "
                f"{int((ranked.review_metrics > 0).sum())} with zero-spread review candidates."
            )
            st.caption(
                f"{int((ranked.scored_metrics == 0).sum())} recent runs have no standardized scores. "
                "Small cohorts, missing data and tied values are not evidence of normality. "
                "Zero-spread review candidates have no score and can reflect small absolute differences."
            )
            if suspects.empty:
                st.info("No recent outlier or review candidates were found. Check coverage before inferring stability.")
            else:
                st.dataframe(suspects.head(100).drop(columns="run_index"), hide_index=True, width="stretch")
                selected = st.selectbox(
                    "Inspect recent candidate",
                    suspects.head(100).run_index.tolist(),
                    format_func=lambda index: str(suspects.set_index("run_index").loc[index, "uid"]),
                )
                candidate = suspects[suspects.run_index == selected].iloc[0]
                st.dataframe(
                    scores[scores.run_index == selected].drop(columns="run_index"), hide_index=True, width="stretch"
                )
                _run_links(str(candidate.uid), str(candidate.model), str(candidate.version))
            st.download_button(
                "Download recent screening CSV",
                ranked.drop(columns="run_index").to_csv(index=False),
                file_name="recent-screening.csv",
                mime="text/csv",
            )
    with st.expander("Recent run data"):
        st.dataframe(data.recent.head(200), hide_index=True, width="stretch")
        st.caption(f"Showing up to 200 recent runs; download includes up to {limit:,}. Summary counts are exact.")
        chosen = st.selectbox("Recent run UID", data.recent.head(200).uid.astype(str).tolist())
        st.link_button("Inspect recent run", "?" + urlencode({"view": "run_detail", "run": chosen}))
        st.download_button(
            "Download recent runs CSV", data.recent.to_csv(index=False), file_name="recent-runs.csv", mime="text/csv"
        )
    cohorts = data.cohorts.head(500)
    selected_cohort = st.selectbox(
        "Investigate recent model/version",
        list(range(len(cohorts))),
        format_func=lambda index: f"{cohorts.iloc[index].model} / {cohorts.iloc[index].version}",
    )
    cohort = cohorts.iloc[selected_cohort]
    st.link_button(
        "Open cohort outlier analysis",
        "?" + urlencode({"view": "outliers", "model": str(cohort.model), "version": str(cohort.version)}),
    )


def show_trends(
    settings: dict[str, Any],
    revision: DatabaseRevision,
    generation: int,
    schema: RunSchema,
    *,
    now: pd.Timestamp | None = None,
) -> None:
    """Plot exact resource/activity aggregates even when detailed runs exceed the analytical window."""
    st.subheader("Trends")
    now = now if now is not None else pd.Timestamp.now(tz="UTC").floor("min")
    try:
        options = TrendOptions.from_mapping(settings.get("trends", {}))
        period = st.selectbox(
            "Group by", ["day", "week", "month"], index=["day", "week", "month"].index(options.period)
        )
        choices = ["overall"]
        if options.platform_column in schema.columns:
            choices.append("platform")
        if options.user_column in schema.columns:
            choices.append("user")
        breakdown = st.selectbox(
            "Break down by",
            choices,
            format_func=lambda value: value.title(),
            index=choices.index(options.breakdown) if options.breakdown in choices else 0,
            key="trend_breakdown",
        )
        options = replace(options, period=period, breakdown=breakdown)
        data = load_trend_activity(revision, generation, schema, options, now)
    except (OSError, ValueError, OverflowError) as error:
        st.error(f"Could not load trends: {error}")
        return
    st.caption(
        f"Past {options.days} days by run timestamp, ending {now.isoformat()}. "
        "All matching database rows contribute; these aggregates do not use a truncated detailed-run window."
    )
    cards = st.columns(4)
    for card, key, title in zip(
        cards,
        ["runs", "models", "versions", "active_users"],
        ["Runs", "Models", "Versions", "Known users"],
        strict=True,
    ):
        card.metric(title, int(data.summary[key]))
    if not data.summary["runs"]:
        st.info("No runs have timestamps in this trend window.")
        return
    periods = data.periods
    chart_data = data.breakdowns if options.breakdown != "overall" else periods
    color = "group" if options.breakdown != "overall" else None
    if color:
        st.caption(
            f"Charts show the top {options.top_users} {options.breakdown} groups by run count, "
            "with all remaining groups pooled into Other. Summary cards remain overall totals."
        )
        activity_metric = st.selectbox(
            "Activity metric",
            ["runs", "models", "versions", "active_users"],
            format_func=lambda value: {
                "runs": "Runs",
                "models": "Active models",
                "versions": "Versions",
                "active_users": "Known users",
            }[value],
        )
        if activity_metric == "runs":
            fig = px.bar(
                chart_data,
                x="period",
                y="runs",
                color=color,
                barmode="stack",
                title=f"Runs per period by {options.breakdown}",
            )
        else:
            fig = px.line(
                chart_data,
                x="period",
                y=activity_metric,
                color=color,
                markers=True,
                title=f"{activity_metric.replace('_', ' ').title()} by {options.breakdown}",
            )
    else:
        fig = px.line(
            periods,
            x="period",
            y=["runs", "models", "active_users"],
            markers=True,
            title="Runs, active models and known users per period",
            labels={"value": "Count", "variable": "Activity"},
        )
    st.plotly_chart(fig, width="stretch")
    st.subheader("Compute usage")
    if not data.available["compute"]:
        st.info(
            f"Compute trends need both `{options.processes_column}` and `{options.wallclock_column}`. "
            "Supply procs and wallclock metadata, or map your columns in [trends]."
        )
    elif not data.summary["compute_runs"]:
        st.info("No valid process-count and wallclock pairs are available. Missing usage is not treated as zero.")
    else:
        st.metric("Total allocated process-hours", f"{data.summary['process_hours']:,.3f}")
        st.plotly_chart(
            px.bar(
                chart_data,
                x="period",
                y="process_hours",
                color=color,
                barmode="stack",
                title="Allocated process-hours per period",
            ),
            width="stretch",
        )
    st.caption(
        f"Compute coverage: {data.summary['compute_runs']:,} of {data.summary['runs']:,} runs. "
        "Process-hours = processes * wallclock * seconds-per-unit / 3600. "
        "This measures allocation, not actual CPU utilization. Processes must be positive integers; "
        "wallclock must be finite and non-negative. Missing or invalid pairs are excluded."
    )
    st.subheader("Memory high-water mark")
    if not data.available["memory"] or not data.summary["memory_runs"]:
        st.info(f"No valid `{options.memory_column}` values are available for memory trends.")
    else:
        if color:
            memory_stat = st.selectbox(
                "Memory statistic",
                ["mean_memory", "peak_memory"],
                format_func=lambda value: "Mean HWM" if value == "mean_memory" else "Peak HWM",
            )
            fig = px.line(
                chart_data,
                x="period",
                y=memory_stat,
                color=color,
                markers=True,
                title=f"Reported memory HWM by {options.breakdown} ({options.memory_unit})",
            )
        else:
            fig = px.line(
                periods,
                x="period",
                y=["mean_memory", "peak_memory"],
                markers=True,
                title=f"Reported memory HWM ({options.memory_unit})",
                labels={"value": options.memory_unit, "variable": "Statistic"},
            )
        st.plotly_chart(fig, width="stretch")
    st.caption(
        f"Memory coverage: {data.summary['memory_runs']:,} of {data.summary['runs']:,} runs. "
        "Mean and peak use finite non-negative values in the configured source units; "
        "no per-process scaling is assumed."
    )
    st.subheader("User and platform share")
    share_metrics = ["runs"]
    if data.summary["compute_runs"] and data.summary["process_hours"] > 0:
        share_metrics.append("process_hours")
    share_metric = st.selectbox(
        "Share measured by",
        share_metrics,
        format_func=lambda value: "Run count" if value == "runs" else "Allocated process-hours",
        key="trend_share_metric",
    )
    st.caption(
        "Shares cover the full selected timeframe. Top groups are ranked by run count; "
        "remaining groups contribute to Other. Missing attribution appears as (unknown). "
        "Process-hour shares include only runs with valid compute measurements."
    )
    for column, dimension, frame, label in zip(
        st.columns(2),
        ["user", "platform"],
        [data.users, data.platforms],
        ["username", "platform"],
        strict=True,
    ):
        with column:
            if not data.available[dimension]:
                st.info(f"{dimension.title()} shares need `{getattr(options, dimension + '_column')}` metadata.")
                continue
            positive = frame[frame[share_metric].fillna(0) > 0]
            if positive.empty:
                st.info(f"No positive usage is available for {dimension} shares.")
                continue
            fig = px.pie(
                positive,
                names=label,
                values=share_metric,
                hole=0.45,
                title=f"{dimension.title()} share of {'runs' if share_metric == 'runs' else 'allocated process-hours'}",
            )
            fig.update_traces(
                textinfo="percent+label", hovertemplate="%{label}: %{value:,.3f} (%{percent})<extra></extra>"
            )
            st.plotly_chart(fig, width="stretch")
            with st.expander(f"{dimension.title()} totals"):
                st.dataframe(frame, hide_index=True, width="stretch")
    st.caption(f"{data.summary['unknown_user_runs']:,} runs have no user attribution.")
    with st.expander("Trend data and column mappings"):
        st.dataframe(periods, hide_index=True, width="stretch")
        st.write(
            {
                "processes": options.processes_column,
                "wallclock": options.wallclock_column,
                "wallclock_seconds_per_unit": options.wallclock_seconds_per_unit,
                "memory": options.memory_column,
                "memory_unit": options.memory_unit,
                "user": options.user_column,
                "platform": options.platform_column,
            }
        )
    if color:
        st.download_button(
            "Download breakdown data CSV",
            chart_data.to_csv(index=False),
            file_name=f"trends-by-{options.breakdown}.csv",
            mime="text/csv",
        )
    st.download_button("Download trend data CSV", periods.to_csv(index=False), file_name="trends.csv", mime="text/csv")
    st.download_button(
        "Download user activity CSV", data.users.to_csv(index=False), file_name="user-activity.csv", mime="text/csv"
    )
    st.download_button(
        "Download platform activity CSV",
        data.platforms.to_csv(index=False),
        file_name="platform-activity.csv",
        mime="text/csv",
    )
