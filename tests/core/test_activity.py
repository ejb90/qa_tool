"""Run-date activity windows and exact resource aggregates."""

from dataclasses import replace

import duckdb
import pandas as pd
import pytest

from qa_tool.core.activity import RecentOptions, TrendOptions, recent_overview, trend_overview, window_start
from qa_tool.core.outliers import score_outlier_runs

NOW = pd.Timestamp("2026-12-07T12:00:00Z")


def sources(frame: pd.DataFrame) -> dict[str, str]:
    """Match the dashboard's canonical aliases, including its optional-name fallback."""
    return {**{column: column for column in frame}, "name": "uid"}


def test_recent_window_uses_run_dates_and_complete_historical_peers() -> None:
    """A newly dated extreme run is compared with old peers, never just the new window."""
    frame = pd.DataFrame(
        {
            "uid": [str(i) for i in range(8)],
            "model": ["a"] * 8,
            "version": ["v1"] * 8,
            "date": ["2026-12-01T12:00:00Z"] * 5
            + ["2026-12-07T12:00:00Z", "2026-12-08T12:00:00Z", "2026-12-06T11:59:59Z"],
            "score": [8, 9, 10, 11, 12, 80, 1000, 10],
            "modified": [False] * 8,
        }
    )
    with duckdb.connect() as connection:
        connection.register("input_rows", frame)
        connection.execute("CREATE TABLE runs AS SELECT * FROM input_rows")
        data = recent_overview(connection, sources(frame), ["score"], cutoff=window_start(NOW, 1), now=NOW, limit=100)
        assert data.summary["runs"] == 1
        assert data.recent.uid.tolist() == ["5"]
        assert data.peer_count == 7
        assert data.peers["_is_recent"].sum() == 1
        scores = score_outlier_runs(data.peers, ["score"])
        assert scores[scores.uid == "5"].iloc[0].status == "outlier"
        assert "6" not in set(data.peers.uid)
        limited = recent_overview(connection, sources(frame), ["score"], cutoff=window_start(NOW, 1), now=NOW, limit=3)
        assert limited.summary["runs"] == 1
        assert limited.peers is None
        assert limited.peer_count == 7


def test_trends_compute_only_valid_pairs_and_keep_unknown_attribution() -> None:
    """Compute requires both inputs; invalid usage and memory cannot silently become zero."""
    frame = pd.DataFrame(
        {
            "uid": ["a", "b", "c", "d", "future"],
            "model": ["m", "m", "n", "n", "n"],
            "version": ["v1"] * 5,
            "date": ["2026-12-07T12:00:00Z"] * 4 + ["2026-12-08T12:00:00Z"],
            "procs": [2, 4, 0, 8, 99],
            "wallclock": [3600, 1800, 1800, None, 3600],
            "memory_hwm": [10, 20, -1, float("inf"), 100],
            "user": ["alice", "bob", "", None, "eve"],
            "platform": ["cluster-a", "cluster-a", "cluster-b", None, "future"],
        }
    )
    with duckdb.connect() as connection:
        connection.register("input_rows", frame)
        connection.execute("CREATE TABLE runs AS SELECT * FROM input_rows")
        result = trend_overview(connection, sources(frame), TrendOptions(), cutoff=window_start(NOW, 1), now=NOW)
        assert result.summary["runs"] == 4
        assert result.summary["process_hours"] == 4
        assert result.summary["compute_runs"] == 2
        assert result.summary["memory_runs"] == 2
        assert result.summary["mean_memory"] == 15
        assert result.summary["peak_memory"] == 20
        assert result.summary["models"] == 2
        assert result.summary["active_users"] == 2
        assert result.summary["unknown_user_runs"] == 2
        assert result.summary["platforms"] == 2
        assert result.users.iloc[0].username == "(unknown)"
        assert result.periods[result.periods.runs > 0].iloc[0].process_hours == 4
        assert result.periods[result.periods.runs == 0].iloc[0].process_hours == 0
        assert pd.isna(result.periods[result.periods.runs == 0].iloc[0].mean_memory)
        scaled = trend_overview(
            connection,
            sources(frame),
            replace(TrendOptions(), wallclock_seconds_per_unit=3600),
            cutoff=window_start(NOW, 1),
            now=NOW,
        )
        assert scaled.summary["process_hours"] == 14400
        missing = trend_overview(
            connection,
            sources(frame),
            replace(TrendOptions(), processes_column="absent"),
            cutoff=window_start(NOW, 1),
            now=NOW,
        )
        assert missing.available["compute"] is False
        assert missing.summary["compute_runs"] == 0
        assert missing.summary["process_hours"] is None


@pytest.mark.parametrize("settings", [{"days": True}, {"days": 0}, {"threshold": float("nan")}, {"minimum_samples": 2}])
def test_recent_options_reject_invalid_controls(settings: dict) -> None:
    """Invalid windows and screening rules fail before database work."""
    with pytest.raises(ValueError):
        RecentOptions.from_mapping(settings)


@pytest.mark.parametrize(
    "settings",
    [{"period": "day'); DROP TABLE runs; --"}, {"days": False}, {"wallclock_seconds_per_unit": 0}, {"top_users": -1}],
)
def test_trend_options_reject_invalid_controls(settings: dict) -> None:
    """Aggregation SQL only accepts validated interval and unit choices."""
    with pytest.raises(ValueError):
        TrendOptions.from_mapping(settings)


def test_trend_gaps_are_zero_activity_but_missing_measurements_stay_unknown() -> None:
    """A day without runs is distinct from a day with unmeasured compute or memory."""
    frame = pd.DataFrame(
        {
            "uid": ["a", "b"],
            "model": ["m", "m"],
            "version": ["v1", "v1"],
            "date": ["2026-12-05T12:00:00Z", "2026-12-07T12:00:00Z"],
            "procs": [2, None],
            "wallclock": [3600, 3600],
            "memory_hwm": [5, None],
        }
    )
    with duckdb.connect() as connection:
        connection.register("input_rows", frame)
        connection.execute("CREATE TABLE runs AS SELECT * FROM input_rows")
        result = trend_overview(connection, sources(frame), TrendOptions(), cutoff=window_start(NOW, 2), now=NOW)
        rows = result.periods.set_index(result.periods.period.dt.day)
        assert rows.loc[6, "runs"] == 0
        assert rows.loc[6, "process_hours"] == 0
        assert rows.loc[7, "runs"] == 1
        assert pd.isna(rows.loc[7, "process_hours"])
        assert pd.isna(rows.loc[6, "mean_memory"])
        assert pd.isna(rows.loc[7, "mean_memory"])


@pytest.mark.parametrize("breakdown", ["platform", "user"])
def test_trend_breakdowns_preserve_totals_including_other_groups(breakdown: str) -> None:
    """Top-group limits pool remaining observations without dropping their compute usage."""
    frame = pd.DataFrame(
        {
            "uid": ["a", "b", "c", "d"],
            "model": ["m"] * 4,
            "version": ["v1"] * 4,
            "date": ["2026-12-07T12:00:00Z"] * 4,
            "procs": [2, 4, 8, None],
            "wallclock": [3600, 3600, 3600, 3600],
            "memory_hwm": [10, 20, 40, None],
            "user": ["alice", "alice", "bob", None],
            "platform": ["cluster-a", "cluster-a", "cluster-b", None],
        }
    )
    with duckdb.connect() as connection:
        connection.register("input_rows", frame)
        connection.execute("CREATE TABLE runs AS SELECT * FROM input_rows")
        result = trend_overview(
            connection,
            sources(frame),
            TrendOptions(breakdown=breakdown, top_users=1),
            cutoff=window_start(NOW, 1),
            now=NOW,
        )
        assert result.breakdowns.runs.sum() == result.summary["runs"] == 4
        assert result.breakdowns.process_hours.sum() == result.summary["process_hours"] == 14
        assert result.breakdowns.compute_runs.sum() == 3
        assert "Other (remaining groups)" in set(result.breakdowns.group)
        assert result.breakdowns[result.breakdowns.runs == 0].process_hours.eq(0).all()

        for shares in (result.users, result.platforms):
            assert shares.runs.sum() == 4
            assert shares.process_hours.sum() == 14
            assert shares.compute_runs.sum() == 3
            assert "Other (remaining groups)" in set(shares.iloc[:, 0])
            assert shares[shares.iloc[:, 0] == "Other (remaining groups)"].runs.item() == 2
