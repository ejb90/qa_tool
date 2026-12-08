"""Activity pages expose recent outliers and optional resource trends."""

import json
from pathlib import Path

import duckdb
import pandas as pd
from streamlit.testing.v1 import AppTest


def test_activity_pages_show_single_metric_recent_outlier_and_compute(tmp_path: Path) -> None:
    """A recent run is assessed against older peers while compute remains exact."""
    frame = pd.DataFrame(
        {
            "uid": [str(i) for i in range(6)],
            "model": ["a"] * 6,
            "version": ["v1"] * 6,
            "date": ["2026-12-01T12:00:00Z"] * 5 + ["2026-12-07T12:00:00Z"],
            "score": [8, 9, 10, 11, 12, 80],
            "procs": [2] * 6,
            "wallclock": [3600] * 6,
            "memory_hwm": [10] * 6,
            "user": ["alice"] * 6,
            "platform": ["cluster-a"] * 6,
            "status": ["passed"] * 5 + ["failed"],
        }
    )
    path = tmp_path / "runs.duckdb"
    with duckdb.connect(str(path)) as connection:
        connection.register("input_rows", frame)
        connection.execute("CREATE TABLE runs AS SELECT * FROM input_rows")

    def script(database: str) -> None:
        import pandas as pd

        from qa_tool.webapp.data import database_revision, load_run_schema
        from qa_tool.webapp.views.activity import show_trends, show_whats_new

        revision = database_revision(database)
        schema = load_run_schema(database, "model", "version", revision)
        now = pd.Timestamp("2026-12-07T12:00:00Z")
        show_whats_new({"whats_new": {"days": 1, "metrics": ["score"]}}, revision, 0, schema, 100, now=now)
        show_trends({"trends": {"days": 7}}, revision, 0, schema, now=now)

    app = AppTest.from_function(script, args=(str(path),)).run(timeout=15)
    assert not app.exception
    assert any("1 with outliers" in item.value for item in app.markdown)
    candidates = next(item.value for item in app.dataframe if "outlier_metrics" in item.value.columns)
    assert candidates.uid.tolist() == ["5"]
    assert candidates.iloc[0].outlier_metrics == 1
    assert next(item for item in app.metric if item.label == "Total allocated process-hours").value == "12.000"
    assert any(link.proto.url == "?view=run_detail&run=5" for link in app.get("link_button"))

    app.selectbox(key="trend_breakdown").select("platform").run(timeout=15)
    assert not app.exception
    assert any(
        '"name":"cluster-a"' in item.proto.spec or '"name": "cluster-a"' in item.proto.spec
        for item in app.get("plotly_chart")
    )
    app.selectbox(key="trend_breakdown").select("user").run(timeout=15)
    assert not app.exception
    assert any(
        '"name":"alice"' in item.proto.spec or '"name": "alice"' in item.proto.spec for item in app.get("plotly_chart")
    )

    charts = [json.loads(item.proto.spec) for item in app.get("plotly_chart")][1:]
    pies = [chart for chart in charts if chart["data"][0]["type"] == "pie"]
    assert len(pies) == 2
    assert {tuple(chart["data"][0]["labels"]) for chart in pies} == {("alice",), ("cluster-a",)}
    assert all(chart["data"][0]["hole"] == 0.45 for chart in pies)
    stacked = [chart for chart in charts if chart.get("layout", {}).get("barmode") == "stack"]
    assert len(stacked) == 1
    assert len(charts) == 3
    app.selectbox(key="trend_share_metric").select("process_hours").run(timeout=15)
    assert not app.exception
    assert sum("share of allocated process-hours" in item.proto.spec for item in app.get("plotly_chart")) == 2

    for metric, expected_type in [("runs", "bar"), ("models", "scatter"), ("mean_memory", "scatter")]:
        app.selectbox(key="trend_metric").select(metric).run(timeout=15)
        assert not app.exception
        charts = [json.loads(item.proto.spec) for item in app.get("plotly_chart")][1:]
        assert len(charts) == 3
        assert charts[0]["data"][0]["type"] == expected_type
        assert sum(chart["data"][0]["type"] == "pie" for chart in charts) == 2
    app.selectbox(key="trend_period").select("month").run(timeout=15)
    assert not app.exception
    assert len(app.get("plotly_chart")) == 4

    app.selectbox(key="trend_metric").select("failed_model_percentage").run(timeout=15)
    assert not app.exception
    charts = [json.loads(item.proto.spec) for item in app.get("plotly_chart")][1:]
    assert len(charts) == 3
    assert charts[0]["layout"]["yaxis"]["range"] == [0, 100]
    assert charts[0]["data"][0]["connectgaps"] is False
    assert "unknown_models" in charts[0]["data"][0]["hovertemplate"]
    assert any("Status coverage: 6 / 6 runs" in caption.value for caption in app.caption)
    app.text_input(key="trend_failed_statuses").set_value("unrecognised-failure").run(timeout=15)
    assert not app.exception
    assert any("No model outcomes can be assessed" in info.value for info in app.info)
    assert len(app.get("plotly_chart")) == 3  # What's New and the unchanged two share charts.
