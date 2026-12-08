"""QA dashboard module for app."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
import streamlit as st

# Streamlit executes an app file with its directory on sys.path. Add the
# directory containing the qa_tool package too, so direct file execution works
# both from a repository checkout and from an installed distribution.
PROJECT_ROOT = Path(__file__).resolve().parents[2]
EXAMPLE_DATABASE = PROJECT_ROOT / "examples" / "runs.duckdb"
NEW_EXAMPLE_DATABASE = PROJECT_ROOT / "examples" / "runs-new.duckdb"
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
# Streamlit watches sibling source packages only when they are on PYTHONPATH.
# Keep core modules in the reload set so a deployment cannot mix old and new APIs.
if (PROJECT_ROOT / "pyproject.toml").is_file():
    source_paths = os.environ.get("PYTHONPATH", "").split(os.pathsep)
    if str(PROJECT_ROOT) not in source_paths:
        os.environ["PYTHONPATH"] = os.pathsep.join([str(PROJECT_ROOT), *filter(None, source_paths)])

from qa_tool.webapp.data import (  # noqa: E402
    DatabaseRevision,
    RunFilters,
    clear_database_caches,
    count_runs,
    database_cache_generation,
    database_cache_ttl_seconds,
    database_max_query_rows,
    database_revision,
    load_run_filter_options,
    load_run_schema,
    load_run_statistics,
    load_run_summary,
    load_runs,
    select_run_filters,
)
from qa_tool.webapp.settings import load_settings  # noqa: E402
from qa_tool.webapp.sharing import shared_view  # noqa: E402
from qa_tool.webapp.summaries import (  # noqa: E402
    show_intro,
    show_navigation_cards,
    show_stored_summary,
    show_tab_summary,
)
from qa_tool.webapp.views import (  # noqa: E402
    show_all_runs,
    show_compare_collection,
    show_compare_run,
    show_models_tab,
    show_outlier_runs,
    show_pie_charts,
    show_regression_policies,
    show_run_detail,
    show_saved_comparisons,
    show_version_comparison,
    show_versions_tab,
)
from qa_tool.webapp.views.activity import show_trends, show_whats_new  # noqa: E402


def cli_app_options(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse application arguments forwarded after Streamlit's separator."""
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--settings")
    parser.add_argument("--allow-unsafe-pickle", action="store_true")
    args, _ = parser.parse_known_args(argv)
    return args


def cli_settings_path(argv: Sequence[str] | None = None) -> str | None:
    """Return the settings path forwarded to the Streamlit application."""
    return cli_app_options(argv).settings


def resolve_database_path(configured_path: str | Path) -> Path:
    """Use the repository example only when the default live database is absent."""
    database_path = Path(configured_path)
    if database_path == Path("runs.duckdb") and not database_path.exists():
        for example in (NEW_EXAMPLE_DATABASE, EXAMPLE_DATABASE):
            if example.exists():
                return example
    return database_path


def show_database_controls(
    revision: DatabaseRevision,
    ttl_seconds: int,
    *,
    show_resolved_path: bool,
) -> None:
    """Show the active database revision and a scoped manual refresh control."""
    refresh_column, status_column = st.columns([1, 5])
    if refresh_column.button("Refresh database", use_container_width=True):
        clear_database_caches()
        st.rerun()

    modified = datetime.fromtimestamp(revision.modified_ns / 1_000_000_000, tz=UTC).isoformat(timespec="seconds")
    size_mib = revision.size / (1024 * 1024)
    ttl_label = f"{ttl_seconds} s" if ttl_seconds else "revision only"
    details = [
        f"Revision: `{Path(revision.resolved_path).parent.name}`",
        f"modified: `{modified}`",
        f"size: `{size_mib:.1f} MiB`",
        f"cache TTL: `{ttl_label}`",
    ]
    if show_resolved_path:
        details.append(f"resolved database: `{revision.resolved_path}`")
    status_column.caption("  |  ".join(details))


def main(settings_path: str | Path | None = None) -> None:
    """Handle main."""
    app_options = cli_app_options()
    try:
        settings = load_settings(settings_path or app_options.settings)
    except FileNotFoundError as error:
        st.set_page_config(page_title="QA Tool", layout="wide")
        st.error(str(error))
        return

    page_title = settings["page"]["title"]
    plot_height = settings["plots"]["height"]

    st.set_page_config(page_title=page_title, layout=settings["page"]["layout"])
    st.title(page_title)
    if app_options.allow_unsafe_pickle:
        st.warning("Unsafe pickle rendering is enabled. Open only trusted pickle artifacts on this local dashboard.")

    db_path = resolve_database_path(settings["database"]["path"])
    show_intro(settings, db_path)

    configured_tabs = [
        ("overview", "Overview"),
        ("whats_new", "What's New"),
        ("trends", "Trends"),
        (
            "all_runs",
            "All Runs",
        ),
        ("versions", "Versions"),
        ("models", "Models"),
        ("compare_versions", "Compare Versions"),
        ("compare_collection", "Compare Collection"),
        ("compare_run", "Compare Run"),
        ("pie_charts", "Pie Charts"),
        ("run_detail", "Run Detail"),
        ("saved_comparisons", "Saved Comparisons"),
        ("regression_policies", "Regression Policies"),
        ("outliers", "Outlier Runs"),
    ]
    enabled_tabs = [(key, label) for key, label in configured_tabs if settings["tabs"].get(key, True)]
    if not enabled_tabs:
        st.warning("No views are enabled in the settings.")
        return
    tab_labels = dict(enabled_tabs)
    requested_view = st.query_params.get("view")
    requested_comparison = st.query_params.get("comparison")
    previous_url_view = st.session_state.get("_qa_tool_url_view")
    selected_tab = st.session_state.get("main_tabs")
    if requested_view == previous_url_view and selected_tab in tab_labels.values():
        default_tab = selected_tab
    elif requested_view in tab_labels:
        default_tab = tab_labels[requested_view]
    elif requested_comparison and "saved_comparisons" in tab_labels:
        default_tab = tab_labels["saved_comparisons"]
    else:
        default_tab = None
    tab_containers = st.tabs(
        [label for _, label in enabled_tabs],
        default=default_tab,
        key="main_tabs",
        on_change="rerun",
    )
    open_tabs = [(key, label, tab) for (key, label), tab in zip(enabled_tabs, tab_containers, strict=True) if tab.open]
    active_key, _, active_tab = open_tabs[0] if open_tabs else (*enabled_tabs[0], tab_containers[0])
    if st.query_params.get("view") != active_key:
        st.query_params["view"] = active_key
    st.session_state["_qa_tool_url_view"] = active_key
    if active_key != "saved_comparisons" and requested_view == active_key and "comparison" in st.query_params:
        del st.query_params["comparison"]
    if active_key != "run_detail" and requested_view == active_key and "run" in st.query_params:
        del st.query_params["run"]
    if active_key != requested_view:
        st.query_params.pop("selection", None)
    enabled_tab_labels = [(key, label) for key, label in enabled_tabs if key != "overview"]

    if active_key == "saved_comparisons":
        with active_tab:
            show_saved_comparisons(settings)
        return

    if not db_path.exists():
        st.error(f"Could not find {db_path}. Add a run with `qa-tool ingest ARTIFACT_DIR` first.")
        return
    if db_path.suffix != ".duckdb":
        st.error("QA Tool requires a DuckDB database with a `.duckdb` extension.")
        return

    try:
        revision = database_revision(db_path)
        cache_ttl_seconds = database_cache_ttl_seconds(settings)
        max_query_rows = database_max_query_rows(settings)
    except (OSError, ValueError) as error:
        st.error(f"Could not identify database revision: {error}")
        return
    show_database_controls(
        revision,
        cache_ttl_seconds,
        show_resolved_path=settings["intro"].get("show_database_path", True),
    )
    cache_generation = database_cache_generation(cache_ttl_seconds)

    if active_key == "overview":
        with active_tab:
            show_navigation_cards(enabled_tab_labels, "main_tabs")
        return

    with shared_view(settings, active_key):
        database_columns = settings["database"].get("columns", {})
        model_column = database_columns.get("model", "model")
        version_column = database_columns.get("version", "version")
        try:
            schema = load_run_schema(
                str(db_path),
                model_column,
                version_column,
                revision,
                cache_generation,
            )
            if active_key in {"whats_new", "trends"}:
                with active_tab:
                    if active_key == "whats_new":
                        show_whats_new(settings, revision, cache_generation, schema, max_query_rows)
                    else:
                        show_trends(settings, revision, cache_generation, schema)
                return
            filter_options = load_run_filter_options(
                str(db_path),
                model_column,
                version_column,
                revision,
                cache_generation,
            )
        except Exception as error:
            st.error(f"Could not load database: {error}")
            return

        metrics = list(schema.metrics)
        filters, metrics = select_run_filters(filter_options, metrics, settings)
        if active_key in {"regression_policies", "outliers"}:
            metrics = list(schema.metrics)
        if active_key == "outliers":
            with active_tab:
                if not filters.models or not filters.versions:
                    st.info("Select models and versions in the shared filters first.")
                    return
                requested_peer = (st.query_params.get("model"), st.query_params.get("version"))
                if requested_peer != st.session_state.get("_outlier_link_target"):
                    for value, options, widget in (
                        (requested_peer[0], filters.models, "outlier_model"),
                        (requested_peer[1], filters.versions, "outlier_version"),
                    ):
                        if value is not None:
                            if value in options:
                                st.session_state[widget] = value
                            else:
                                st.warning(f"Linked peer value `{value}` is unavailable in the shared filters.")
                model = st.selectbox("Peer model", filters.models, key="outlier_model")
                version = st.selectbox("Peer version", filters.versions, key="outlier_version")
                st.query_params["model"] = str(model)
                st.query_params["version"] = str(version)
                st.session_state["_outlier_link_target"] = (str(model), str(version))
            filters = replace(filters, models=(model,), versions=(version,))
        if active_key == "run_detail" and st.query_params.get("run"):
            filters = RunFilters(uid=st.query_params["run"])
            metrics = list(schema.metrics)
        try:
            statistics = load_run_statistics(
                str(db_path),
                model_column,
                version_column,
                revision,
                cache_generation,
                filters,
                tuple(metrics),
            )
        except Exception as error:
            st.error(f"Could not summarize database: {error}")
            return

        with active_tab:
            if active_key == "all_runs":
                stored_summary = load_run_summary(str(db_path), revision, cache_generation)
                if stored_summary is not None:
                    st.subheader("Database summary")
                    st.caption("Saved statistics for the whole database, independent of the current filters.")
                    show_stored_summary(stored_summary)
                st.subheader("Filtered run summary")
                show_tab_summary(pd.DataFrame(), settings, "all_runs", metrics, statistics)
                show_all_runs(
                    str(db_path),
                    model_column,
                    version_column,
                    revision,
                    cache_generation,
                    filters,
                    schema,
                    settings,
                )
                return

        base_columns = ["uid", "name", "model", "version", "date"]
        view_columns = {
            "versions": ["modified"],
            "models": ["modified"],
            "outliers": ["modified"],
            "compare_run": ["artifact"],
            "run_detail": ["artifact"],
        }.get(active_key, [])
        if active_key in {"compare_collection", "regression_policies"}:
            view_columns = [column for column in schema.columns if column not in schema.metrics]
        if active_key in {"models", "versions", "compare_versions", "compare_collection"}:
            view_columns = [*view_columns, *schema.metrics]
        projected_columns = tuple(
            dict.fromkeys(column for column in [*base_columns, *view_columns, *metrics] if column in schema.columns)
        )
        try:
            matching_rows = count_runs(
                str(db_path),
                model_column,
                version_column,
                revision,
                cache_generation,
                filters,
            )
            filtered = load_runs(
                str(db_path),
                model_column,
                version_column,
                revision,
                cache_generation,
                projected_columns,
                filters,
                max_query_rows,
            )
        except Exception as error:
            st.error(f"Could not query database: {error}")
            return
        if matching_rows > max_query_rows:
            st.warning(
                f"This view is using the {max_query_rows:,} most recent of {matching_rows:,} matching runs. "
                "Narrow the shared filters to analyse the complete selection."
            )

        with active_tab:
            if active_key == "versions":
                show_versions_tab(
                    filtered,
                    settings,
                    metrics,
                    plot_height,
                    evidence_metrics=list(schema.metrics),
                    complete_selection=matching_rows <= max_query_rows,
                )
            elif active_key == "models":
                show_models_tab(
                    filtered,
                    settings,
                    metrics,
                    plot_height,
                    evidence_metrics=list(schema.metrics),
                    complete_selection=matching_rows <= max_query_rows,
                )
            elif active_key == "compare_versions":
                show_tab_summary(filtered, settings, "compare_versions", metrics, statistics)
                show_version_comparison(
                    filtered, settings, metrics, plot_height, complete_selection=matching_rows <= max_query_rows
                )
            elif active_key == "compare_collection":
                show_tab_summary(filtered, settings, "compare_collection", metrics, statistics)
                show_compare_collection(
                    filtered, settings, metrics, plot_height, complete_selection=matching_rows <= max_query_rows
                )
            elif active_key == "regression_policies":
                show_regression_policies(
                    filtered, settings, metrics, complete_selection=matching_rows <= max_query_rows
                )
            elif active_key == "outliers":
                show_outlier_runs(filtered, metrics, complete_selection=matching_rows <= max_query_rows)
            elif active_key == "compare_run":
                show_compare_run(filtered, settings, metrics, plot_height)
            elif active_key == "pie_charts":
                show_tab_summary(filtered, settings, "pie_charts", metrics, statistics)
                show_pie_charts(filtered, metrics, plot_height)
            elif active_key == "run_detail":
                show_tab_summary(filtered, settings, "run_detail", metrics, statistics)
                show_run_detail(filtered, settings, allow_unsafe_pickle=app_options.allow_unsafe_pickle)


if __name__ == "__main__":
    main()
