"""Run-level outlier workflows remain inspectable without changing data."""

from streamlit.testing.v1 import AppTest


def test_outlier_view_ranks_runs_and_exposes_metric_evidence() -> None:
    """A run unusual in two parameters is inspectable and links to its exact UID."""

    def script() -> None:
        import pandas as pd

        from qa_tool.webapp.views.outliers import show_outlier_runs

        runs = pd.DataFrame(
            {
                "uid": ["a", "b", "c", "d", "weird &/uid"],
                "model": ["h2"] * 5,
                "version": ["v1"] * 5,
                "score": [9, 10, 10, 11, 100],
                "error": [9, 10, 10, 11, -100],
            }
        )
        show_outlier_runs(runs, ["score", "error"])

    app = AppTest.from_function(script).run()
    assert not app.exception
    assert any("1 with outlier metrics" in item.value for item in app.markdown)
    ranking = next(item.value for item in app.dataframe if "outlier_metrics" in item.value.columns)
    assert ranking.iloc[0].uid == "weird &/uid"
    assert ranking.iloc[0].outlier_metrics == 2
    assert app.get("link_button")[0].proto.url == "?view=run_detail&run=weird+%26%2Fuid"
    assert len(app.get("plotly_chart")) == 2
    # Raising the cutoff updates the candidate selection without rewriting peer data.
    app.number_input[0].set_value(1000.0).run()
    assert not app.exception
    assert any("No outlier or zero-spread" in item.value for item in app.info)


def test_outlier_view_refuses_incomplete_cohort() -> None:
    """A truncated cohort cannot produce misleading peer scores."""

    def script() -> None:
        import pandas as pd

        from qa_tool.webapp.views.outliers import show_outlier_runs

        show_outlier_runs(pd.DataFrame(), ["score"], complete_selection=False)

    app = AppTest.from_function(script).run()
    assert not app.exception
    assert any("exceeds the analytical row limit" in item.value for item in app.warning)
    assert not app.get("plotly_chart")


def test_outlier_view_includes_run_flagged_in_just_one_parameter() -> None:
    """A normal second metric cannot hide a run extreme in the first metric."""

    def script() -> None:
        import pandas as pd

        from qa_tool.webapp.views.outliers import show_outlier_runs

        runs = pd.DataFrame(
            {
                "uid": ["a", "b", "c", "d", "odd"],
                "model": ["h2"] * 5,
                "version": ["v1"] * 5,
                "score": [9, 10, 10, 11, 100],
                "other": [9, 10, 11, 12, 10],
            }
        )
        show_outlier_runs(runs, ["score", "other"])

    app = AppTest.from_function(script).run()
    assert not app.exception
    ranking = next(item.value for item in app.dataframe if "outlier_metrics" in item.value.columns)
    assert ranking.uid.tolist() == ["odd"]
    assert ranking.iloc[0].outlier_metrics == 1
    assert ranking.iloc[0].flagged_parameters == "score"
