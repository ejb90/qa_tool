"""Heatmap controls integrate with shared policies and version selections."""

import json
from pathlib import Path

import pandas as pd
from streamlit.testing.v1 import AppTest

from qa_tool.core.gates import parse_gate_policy
from qa_tool.core.heatmaps import regression_cells
from qa_tool.core.policies import save_policy_revision
from qa_tool.webapp.heatmaps import regression_heatmap, version_order


def test_heatmap_values_labels_and_version_order() -> None:
    """Plot values preserve the boundary and unknown state with semantic version ordering."""
    policy = parse_gate_policy(
        {"schema_version": 1, "metrics": {"score": {"direction": "increase", "absolute_tolerance": 1}}}
    )
    base = pd.DataFrame({"model": ["a"], "score": [1]})
    test = pd.DataFrame({"model": ["a"], "score": [2]})
    fig = regression_heatmap(regression_cells(base, test, policy), ["score"])
    assert fig.data[0].z[0][0] == 1
    assert fig.data[0].text[0][0].startswith("PASS")
    assert version_order(pd.Series(["v10", "v2", "nightly"])) == ["v2", "v10", "nightly"]


def test_evidence_ui_uses_reference_samples_and_selected_versions(tmp_path: Path) -> None:
    """Version selection limits the matrix and sample thresholds control unknown cells."""
    save_policy_revision(
        tmp_path,
        "release",
        parse_gate_policy(
            {
                "schema_version": 1,
                "metrics": {"score": {"direction": "increase", "percentage_tolerance": 5}},
            }
        ),
    )

    def script(root: str) -> None:
        import pandas as pd

        from qa_tool.webapp.heatmaps import show_comparison_heatmap, show_model_evidence

        runs = pd.DataFrame({"model": ["a"] * 6, "version": ["v1"] * 3 + ["v2"] * 3, "score": [1, 1, 1, 2, 2, 2]})
        settings = {"policies": {"save_path": root}}
        show_model_evidence(runs, settings, ["score"], "evidence")
        show_comparison_heatmap(runs.iloc[:3], runs.iloc[3:], settings, "comparison")

    app = AppTest.from_function(script, args=(str(tmp_path),)).run()
    assert not app.exception
    assert len(app.get("plotly_chart")) == 2
    app.radio(key="evidence_mode").set_value("Policy stability").run()
    assert not app.exception
    app.multiselect(key="evidence_versions").set_value(["v2"]).run()
    assert not app.exception
    # Plotly specs include the selected matrix and explicit rule-count labels.
    spec = app.get("plotly_chart")[0].proto.spec
    plot = json.loads(spec)["data"][0]
    assert plot["text"] == [["0/1 pass"]]
    assert plot["x"] == ["v2"]
    app.number_input(key="evidence_minimum").set_value(4).run()
    assert not app.exception
    assert "Insufficient evidence" in app.get("plotly_chart")[0].proto.spec
