"""Comparison links restore selections in independent Streamlit sessions."""

from datetime import date
from pathlib import Path

import duckdb
import pytest
from streamlit.testing.v1 import AppTest

from qa_tool.webapp.sharing import MAX_LINK_BYTES, load_view, save_view


def test_shared_view_ids_are_stable_and_verified(tmp_path: Path) -> None:
    """Identical settings reuse one bounded JSON record and dates round-trip."""
    values = {"dates": (date(2026, 12, 1), date(2026, 12, 7)), "models": ["a", "b"]}
    identifier = save_view(tmp_path, "models", values)
    assert save_view(tmp_path, "models", dict(reversed(list(values.items())))) == identifier
    assert load_view([tmp_path / "missing", tmp_path], identifier, "models")["dates"] == [
        {"date": "2026-12-01"},
        {"date": "2026-12-07"},
    ]
    assert len(list((tmp_path / "view-links").glob("*.json"))) == 1
    with pytest.raises(ValueError, match="match this view"):
        load_view([tmp_path], identifier, "versions")
    with pytest.raises(ValueError, match="Invalid"):
        load_view([tmp_path], "../../secret", "models")
    with pytest.raises(ValueError, match="not found"):
        load_view([tmp_path], "0" * 32, "models")
    with pytest.raises(ValueError, match="size limit"):
        save_view(tmp_path, "models", {"text": "x" * MAX_LINK_BYTES})
    path = tmp_path / "view-links" / f"{identifier}.json"
    path.write_text("{}")
    with pytest.raises(ValueError, match="verification"):
        load_view([tmp_path], identifier, "models")


def dashboard(settings_path: str) -> None:
    """Run the real dashboard with isolated storage."""
    from qa_tool.webapp.app import main

    main(settings_path)


@pytest.fixture
def settings_path(tmp_path: Path) -> Path:
    """Create two models and versions with collection and resource metadata."""
    database_path = tmp_path / "runs.duckdb"
    with duckdb.connect(str(database_path)) as connection:
        connection.execute("""
            CREATE TABLE runs AS SELECT
                'r' || i AS uid, 'run-' || i AS name,
                CASE WHEN i % 2 = 0 THEN 'a' ELSE 'b' END AS model,
                CASE WHEN i < 4 THEN 'v1' ELSE 'v2' END AS version,
                TIMESTAMP '2026-12-01' + (i % 3) * INTERVAL 1 DAY AS date,
                CAST(i AS DOUBLE) AS density, CAST(i * 2 AS DOUBLE) AS error,
                i % 2 = 0 AS modified,
                CASE WHEN i < 4 THEN 'main' ELSE 'topic' END AS git_branch
            FROM range(8) AS t(i)
        """)
    path = tmp_path / "settings.toml"
    path.write_text(f'''[database]
path = "{database_path}"
[archive]
save_path = "{tmp_path / "archive"}"
search_paths = ["{tmp_path / "archive"}"]
''')
    return path


def open_view(settings_path: Path, params: dict[str, str]) -> AppTest:
    """Open a link without transferring session state from another browser."""
    app = AppTest.from_function(dashboard, args=(str(settings_path),))
    app.query_params.update(params)
    return app.run(timeout=15)


@pytest.mark.parametrize("view", ["models", "versions", "compare_versions", "compare_collection", "compare_run"])
def test_link_restores_comparison_in_fresh_session(settings_path: Path, view: str) -> None:
    """Every supported view updates its address and hydrates its actual controls."""
    app = open_view(settings_path, {"view": view})
    assert not app.exception
    first_id = app.query_params["selection"][0]
    if view == "models":
        app.selectbox(key="models_plot_model").select("b")
        app.selectbox(key="models_plot_metric").select("error")
        expected = {"models_plot_model": "b", "models_plot_metric": "error"}
    elif view == "versions":
        app.selectbox(key="versions_cdf_version").select("v1")
        app.selectbox(key="versions_cdf_metric").select("error")
        expected = {"versions_cdf_version": "v1", "versions_cdf_metric": "error"}
    elif view == "compare_versions":
        app.selectbox(key="compare_versions_base").select("v2")
        app.selectbox(key="compare_versions_test").select("v1")
        app.selectbox(key="compare_versions_delta_metric").select("error")
        expected = {
            "compare_versions_base": "v2",
            "compare_versions_test": "v1",
            "compare_versions_delta_metric": "error",
        }
    elif view == "compare_collection":
        app.selectbox(key="compare_collection_parameter").select("git_branch").run(timeout=15)
        app.text_input(key="compare_collection_base_string_name").set_value("Baseline branch")
        app.text_input(key="compare_collection_test_string_name").set_value("Feature branch")
        expected = {
            "compare_collection_parameter": "git_branch",
            "compare_collection_base_string_name": "Baseline branch",
        }
    else:
        app.selectbox(key="compare_run_top").select("r6")
        app.selectbox(key="compare_run_bottom").select("r1")
        expected = {"compare_run_top": "r6", "compare_run_bottom": "r1"}
    app.multiselect(key="shared_metrics").set_value(["error", "density"])
    app.run(timeout=15)
    assert not app.exception
    identifier = app.query_params["selection"][0]
    assert identifier != first_id
    receiver = open_view(settings_path, {"view": view, "selection": identifier})
    assert not receiver.exception
    for key, value in expected.items():
        assert receiver.session_state[key] == value
    assert receiver.multiselect(key="shared_metrics").value == ["error", "density"]
    assert receiver.query_params["selection"][0] == identifier
    assert not receiver.warning
    receiver.run(timeout=15)
    assert receiver.query_params["selection"][0] == identifier


def test_missing_selection_is_explicit_and_recovers(settings_path: Path) -> None:
    """A deleted link never pretends to restore the requested selections."""
    app = open_view(settings_path, {"view": "models", "selection": "0" * 32})
    assert not app.exception
    assert any("Could not restore" in warning.value for warning in app.warning)
    assert app.query_params["selection"][0] != "0" * 32


def test_unavailable_choices_are_reported(settings_path: Path) -> None:
    """Changed databases produce a visible warning instead of a broken widget."""
    root = settings_path.parent / "archive"
    identifier = save_view(root, "models", {"models_plot_model": "deleted-model"})
    app = open_view(settings_path, {"view": "models", "selection": identifier})
    assert not app.exception
    assert any("no longer available" in warning.value for warning in app.warning)


def test_unwritable_archive_does_not_claim_link_is_ready(settings_path: Path) -> None:
    """Storage failures leave working controls with an explicit sharing error."""
    (settings_path.parent / "archive").write_text("This is a file, not a directory.")
    app = open_view(settings_path, {"view": "models"})
    assert not app.exception
    assert "selection" not in app.query_params
    assert any("Could not create a sharing link" in warning.value for warning in app.warning)


def test_collection_dates_and_back_navigation_restore(settings_path: Path) -> None:
    """Date windows survive sharing and an earlier link can replace an active view."""
    app = open_view(settings_path, {"view": "compare_collection"})
    app.selectbox(key="compare_collection_parameter").select("date").run(timeout=15)
    app.date_input(key="compare_collection_base_date_window").set_value((date(2026, 12, 1), date(2026, 12, 2)))
    app.date_input(key="compare_collection_test_date_window").set_value((date(2026, 12, 2), date(2026, 12, 3)))
    app.text_input(key="compare_collection_base_date_name").set_value("Early")
    app.text_input(key="compare_collection_test_date_name").set_value("Late")
    app.run(timeout=15)
    identifier = app.query_params["selection"][0]
    receiver = open_view(settings_path, {"view": "compare_collection", "selection": identifier})
    assert not receiver.exception
    assert receiver.date_input(key="compare_collection_base_date_window").value == (
        date(2026, 12, 1),
        date(2026, 12, 2),
    )
    receiver.text_input(key="compare_collection_base_date_name").set_value("Changed").run(timeout=15)
    assert receiver.query_params["selection"][0] != identifier
    receiver.query_params["selection"] = identifier
    receiver.run(timeout=15)
    assert receiver.text_input(key="compare_collection_base_date_name").value == "Early"
    receiver.session_state["main_tabs"] = "Overview"
    receiver.run(timeout=15)
    assert "selection" not in receiver.query_params
