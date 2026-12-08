"""Snapshot controls honor format defaults and reopen every data representation."""

from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from qa_tool.core.archive import list_comparison_archives


def archive_page(root: str) -> None:
    """Render the real save controls, then the saved-comparison reader."""
    import pandas as pd
    import streamlit as st

    from qa_tool.webapp.exports import show_comparison_archive_controls
    from qa_tool.webapp.views.saved_comparisons import show_saved_comparisons

    settings = {"archive": {"save_path": root, "search_paths": [root]}}
    if st.query_params.get("view") == "saved_comparisons":
        show_saved_comparisons(settings)
        return
    base = pd.DataFrame({"uid": ["001"], "model": ["m"], "error": [1.0]})
    show_comparison_archive_controls(
        settings=settings,
        comparison_type="versions",
        base_label="v1",
        test_label="v2",
        base_runs=base,
        test_runs=base.assign(uid="002", error=2.0),
        comparison=pd.DataFrame({"metric": ["error"], "delta": [1.0]}),
        metrics=["error"],
        key="test",
    )


@pytest.mark.parametrize("data_format", ["parquet", "json", "csv", "all"])
def test_save_and_reopen_selected_formats(tmp_path: Path, data_format: str) -> None:
    """Format choices affect actual files, filenames, MIME types, and recovery."""
    app = AppTest.from_function(archive_page, args=(str(tmp_path),)).run()
    assert app.selectbox(key="test_archive_format").value == "tar.gz"
    assert app.selectbox(key="test_data_format").value == "parquet"
    app.selectbox(key="test_data_format").select(data_format)
    app.selectbox(key="test_archive_format").select("zip")
    app.button(key="test_save").click().run()
    assert not app.exception
    archive = list_comparison_archives(tmp_path)[0]
    assert archive.manifest["data_format"] == data_format
    assert archive.manifest["archive_format"] == "zip"
    assert app.get("download_button")[0].proto.label == "Download snapshot zip"
    receiver = AppTest.from_function(archive_page, args=(str(tmp_path),))
    receiver.query_params.update({"view": "saved_comparisons", "comparison": archive.snapshot_id})
    receiver.run()
    assert not receiver.exception
    comparison = next(frame.value for frame in receiver.dataframe if "delta" in frame.value)
    pd.testing.assert_frame_equal(comparison, pd.DataFrame({"metric": ["error"], "delta": [1.0]}))
    assert receiver.selectbox(key="saved_archive_format").value == "tar.gz"
    assert receiver.get("download_button")[0].proto.label == "Download snapshot tar.gz"
