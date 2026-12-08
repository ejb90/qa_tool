"""QA dashboard module for exports."""

from __future__ import annotations

import re
import zipfile
from io import BytesIO
from pathlib import Path

import pandas as pd
import streamlit as st

from qa_tool.core.archive import (
    ARCHIVE_FORMATS,
    DATA_FORMATS,
    ArchiveOptions,
    ComparisonArchive,
    comparison_archive_bytes,
    create_comparison_archive,
)
from qa_tool.core.artifacts import ArtifactLimits


def export_name(value: str) -> str:
    """Handle export name."""
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", str(value)).strip("_") or "data"


def dataframes_to_zip(dataframes: dict[str, pd.DataFrame]) -> bytes:
    """Handle dataframes to zip."""
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, dataframe in dataframes.items():
            archive.writestr(
                f"{export_name(name)}.csv",
                dataframe.to_csv(index=False),
            )
    return buffer.getvalue()


def show_export_download(
    label: str,
    dataframes: dict[str, pd.DataFrame],
    file_name: str,
    key: str,
) -> None:
    """Handle show export download."""
    if not dataframes:
        return
    st.download_button(
        label,
        data=dataframes_to_zip(dataframes),
        file_name=file_name,
        mime="application/zip",
        key=key,
        use_container_width=True,
    )


def select_archive_formats(settings: dict[str, object], key: str) -> ArchiveOptions | None:
    """Offer independent choices for portable compression and stored table formats."""
    archive_settings = settings.get("archive", {})
    try:
        defaults = ArchiveOptions.from_mapping(archive_settings if isinstance(archive_settings, dict) else {})
    except ValueError as error:
        st.error(f"Invalid archive settings: {error}")
        return None
    columns = st.columns(2)
    archive_format = columns[0].selectbox(
        "Archive format",
        list(ARCHIVE_FORMATS),
        index=list(ARCHIVE_FORMATS).index(defaults.archive_format),
        key=f"{key}_archive_format",
    )
    data_format = columns[1].selectbox(
        "Data format",
        DATA_FORMATS,
        index=DATA_FORMATS.index(defaults.data_format),
        format_func=lambda value: (
            "All (Parquet, JSON, CSV)" if value == "all" else value.upper() if value in {"csv", "json"} else "Parquet"
        ),
        key=f"{key}_data_format",
    )
    return ArchiveOptions(archive_format, data_format)


def show_archive_download(archive: ComparisonArchive, key: str, *, archive_format: str | None = None) -> None:
    """Download the saved files using their selected portable archive format."""
    archive_format = archive_format or archive.manifest.get("archive_format", "tar.gz")
    st.download_button(
        f"Download snapshot {archive_format}",
        comparison_archive_bytes(archive, archive_format),
        file_name=f"{archive.path.name}.{archive_format}",
        mime=ARCHIVE_FORMATS[archive_format],
        key=key,
        use_container_width=True,
    )


def show_comparison_archive_controls(
    *,
    settings: dict[str, object],
    comparison_type: str,
    base_label: str,
    test_label: str,
    base_runs: pd.DataFrame,
    test_runs: pd.DataFrame,
    comparison: pd.DataFrame,
    metrics: list[str],
    key: str,
    parameters: dict[str, object] | None = None,
    artifact_paths: dict[str, Path] | None = None,
) -> None:
    """Save and download a durable comparison snapshot from Streamlit."""
    archive_settings = settings.get("archive", {})
    archive_root = (
        str(archive_settings.get("save_path", "qa_tool_archive"))
        if isinstance(archive_settings, dict)
        else "qa_tool_archive"
    )
    state_key = f"{key}_saved_archive"
    with st.expander("Preserve this comparison", expanded=False):
        formats = select_archive_formats(settings, key)
        if formats is None:
            return
        _show_archive_controls(
            archive_root=archive_root,
            formats=formats,
            settings=settings,
            comparison_type=comparison_type,
            base_label=base_label,
            test_label=test_label,
            base_runs=base_runs,
            test_runs=test_runs,
            comparison=comparison,
            metrics=metrics,
            key=key,
            parameters=parameters,
            artifact_paths=artifact_paths,
            state_key=state_key,
        )


def _show_archive_controls(
    *,
    archive_root: str,
    formats: ArchiveOptions,
    settings: dict[str, object],
    comparison_type: str,
    base_label: str,
    test_label: str,
    base_runs: pd.DataFrame,
    test_runs: pd.DataFrame,
    comparison: pd.DataFrame,
    metrics: list[str],
    key: str,
    parameters: dict[str, object] | None,
    artifact_paths: dict[str, Path] | None,
    state_key: str,
) -> None:
    selection = (
        formats.archive_format,
        formats.data_format,
        comparison_type,
        base_label,
        test_label,
        tuple(base_runs.get("uid", pd.Series(dtype=str)).astype(str)),
        tuple(test_runs.get("uid", pd.Series(dtype=str)).astype(str)),
        tuple(metrics),
    )
    with st.container():
        st.caption("Save the selected runs, calculated results, standalone report, and integrity checks together.")
        if st.button("Save comparison snapshot", key=f"{key}_save", use_container_width=True):
            archive = create_comparison_archive(
                archive_root,
                comparison_type=comparison_type,
                base_label=base_label,
                test_label=test_label,
                base_runs=base_runs,
                test_runs=test_runs,
                comparison=comparison,
                metrics=metrics,
                parameters=parameters,
                artifact_paths=artifact_paths,
                artifact_limits=ArtifactLimits.from_mapping(settings.get("artifacts")),
                archive_format=formats.archive_format,
                data_format=formats.data_format,
            )
            st.session_state[state_key] = {"archive": archive, "selection": selection}
            st.query_params["view"] = "saved_comparisons"
            st.query_params["comparison"] = archive.snapshot_id

        saved = st.session_state.get(state_key)
        if not saved or saved.get("selection") != selection:
            return
        archive = saved.get("archive")
        if not isinstance(archive, ComparisonArchive):
            return
        st.success(f"Saved comparison `{archive.snapshot_id}` to `{archive.path}`.")
        st.caption("The current browser address now links to this saved comparison.")
        st.link_button(
            "Open saved comparison",
            f"?view=saved_comparisons&comparison={archive.snapshot_id}",
            width="stretch",
        )
        show_archive_download(archive, f"{key}_download")
