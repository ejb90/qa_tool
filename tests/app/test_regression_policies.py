"""Exercise policy editing, persistence and evaluated evidence through Streamlit."""

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from qa_tool.core.archive import list_comparison_archives, verify_comparison_archive
from qa_tool.core.gates import GatePolicy, parse_gate_policy
from qa_tool.core.policies import read_policy_revision, save_policy_revision
from qa_tool.webapp.views.regression_policies import policy_editor_rows, policy_from_editor


def policy() -> GatePolicy:
    """Return a policy that rejects the test score increase."""
    return parse_gate_policy(
        {
            "schema_version": 1,
            "metrics": {
                "score": {"direction": "increase", "percentage_tolerance": 5.0},
            },
        }
    )


def test_editor_retains_unavailable_rules_and_validates_each_parameter() -> None:
    """Unavailable rules survive editing and each enabled rule needs a tolerance."""
    rows = policy_editor_rows(["runtime"], policy())
    assert set(rows.metric) == {"runtime", "score"}
    assert policy_from_editor(rows, "fail") == policy()
    rows.loc[rows.metric == "runtime", "enabled"] = True
    with pytest.raises(ValueError, match="at least one tolerance"):
        policy_from_editor(rows, "fail")
    rows.loc[rows.metric == "runtime", "absolute_tolerance"] = 0.0
    assert policy_from_editor(rows, "fail").metric_names == ["runtime", "score"]


def run_editor(tmp_path: Path, *, complete: bool = True) -> AppTest:
    """Run an isolated policy editor with a known regression."""

    def script(root: str, complete: bool) -> None:
        import pandas as pd

        from qa_tool.webapp.views.regression_policies import show_regression_policies

        runs = pd.DataFrame(
            {
                "uid": ["a", "b"],
                "model": ["h2", "h2"],
                "version": ["v1", "v2"],
                "score": [1.0, 1.2],
                "branch": ["main", "candidate"],
            }
        )
        show_regression_policies(
            runs,
            {
                "policies": {"save_path": root + "/policies"},
                "archive": {"save_path": root + "/archive"},
            },
            ["score"],
            complete_selection=complete,
        )

    return AppTest.from_function(script, args=(str(tmp_path), complete)).run()


def test_load_save_evaluate_and_preserve_policy(tmp_path: Path) -> None:
    """Web evaluation and saved evidence agree with the loaded policy."""
    original = save_policy_revision(tmp_path / "policies", "release", policy())
    app = run_editor(tmp_path)
    assert not app.exception
    app.selectbox(key="policy_revision").select(original.name).run()
    assert not app.exception
    assert any("FAILED" in item.value for item in app.error)
    next(button for button in app.button if button.label == "Save policy revision").click().run()
    assert not app.exception
    assert len(list((tmp_path / "policies").glob("*.toml"))) == 2
    assert read_policy_revision(tmp_path / "policies", original.name) == policy()
    next(button for button in app.button if button.label == "Preserve evaluated comparison").click().run()
    assert not app.exception
    archives = list_comparison_archives(tmp_path / "archive")
    assert len(archives) == 1
    archive = archives[0]
    assert verify_comparison_archive(archive) == []
    assert archive.manifest["gate"]["failed"] == 1
    assert read_policy_revision(archive.path, "gate-policy.toml") == policy()
    assert "<failure" in (archive.path / "gate-results.xml").read_text()
    app.run()
    assert any(link.label == "Open saved comparison" for link in app.get("link_button"))

    def saved_view(root: str) -> None:
        from qa_tool.webapp.views.saved_comparisons import show_saved_comparisons

        show_saved_comparisons({"archive": {"search_paths": [root + "/archive"]}})

    saved = AppTest.from_function(saved_view, args=(str(tmp_path),)).run()
    assert not saved.exception
    assert any("failed" in item.value for item in saved.markdown)
    assert any("percentage_tolerance = 5.0" in item.value for item in saved.code)
    app.radio[0].set_value("Collections").run()
    assert not app.exception
    assert any("FAILED" in item.value for item in app.error)


def test_truncated_selection_cannot_be_evaluated(tmp_path: Path) -> None:
    """Incomplete selections cannot produce an authoritative regression result."""
    path = save_policy_revision(tmp_path / "policies", "release", policy())
    app = run_editor(tmp_path, complete=False)
    app.selectbox(key="policy_revision").select(path.name).run()
    assert not app.exception
    assert any("complete selection" in item.value for item in app.warning)
    assert not any(button.label == "Preserve evaluated comparison" for button in app.button)
