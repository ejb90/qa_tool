"""Run-timestamp windows and database-side activity aggregates."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import duckdb
import pandas as pd


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def positive_integer(value: object, name: str) -> int:
    """Validate bounded-window controls without silently accepting booleans."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{name} must be a positive integer")
    return value


def window_start(now: pd.Timestamp, days: int) -> pd.Timestamp:
    """Subtract UTC days with explicit datetime units."""
    return pd.Timestamp(now.to_pydatetime() - timedelta(days=days))


def complete_periods(periods: pd.DataFrame, period: str, cutoff: pd.Timestamp, now: pd.Timestamp) -> pd.DataFrame:
    """Distinguish empty activity buckets from runs with unknown resource measurements."""
    cursor = cutoff.to_pydatetime().replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "week":
        cursor -= timedelta(days=cursor.weekday())
    elif period == "month":
        cursor = cursor.replace(day=1)
    buckets = []
    while cursor <= now.to_pydatetime():
        buckets.append(cursor)
        if period == "month":
            cursor = (
                cursor.replace(year=cursor.year + 1, month=1)
                if cursor.month == 12
                else cursor.replace(month=cursor.month + 1)
            )
        else:
            cursor += timedelta(days=7 if period == "week" else 1)
    periods["period"] = pd.to_datetime(periods["period"], utc=True)
    result = periods.set_index("period").reindex(pd.DatetimeIndex(buckets, name="period"))
    empty = result["runs"].isna()
    for column in (
        "runs",
        "models",
        "versions",
        "active_users",
        "platforms",
        "compute_runs",
        "memory_runs",
        "unknown_user_runs",
        "status_runs",
        "unknown_status_runs",
        "missing_model_runs",
    ):
        if column in result:
            result[column] = result[column].fillna(0).astype(int)
    result.loc[empty, "process_hours"] = 0.0
    return result.reset_index()


@dataclass(frozen=True)
class RecentOptions:
    """Configured recent-run window and independent per-metric outlier screen."""

    days: int = 7
    threshold: float = 3.5
    minimum_samples: int = 5
    metrics: tuple[str, ...] = ()
    include_modified: bool = False

    @classmethod
    def from_mapping(cls, settings: dict[str, Any]) -> RecentOptions:
        """Validate recent-data options from dashboard TOML."""
        days = positive_integer(settings.get("days", 7), "whats_new.days")
        minimum = positive_integer(settings.get("minimum_samples", 5), "whats_new.minimum_samples")
        threshold = settings.get("threshold", 3.5)
        if (
            isinstance(threshold, bool)
            or not isinstance(threshold, int | float)
            or not math.isfinite(threshold)
            or threshold <= 0
        ):
            raise ValueError("whats_new.threshold must be positive and finite")
        if minimum < 3:
            raise ValueError("whats_new.minimum_samples must be at least three")
        metrics = settings.get("metrics", [])
        if not isinstance(metrics, list) or not all(isinstance(value, str) for value in metrics):
            raise ValueError("whats_new.metrics must be a list of column names")
        modified = settings.get("include_modified", False)
        if not isinstance(modified, bool):
            raise ValueError("whats_new.include_modified must be true or false")
        return cls(days, float(threshold), minimum, tuple(dict.fromkeys(metrics)), modified)


@dataclass(frozen=True)
class TrendOptions:
    """Column mappings and units for resource/activity reporting."""

    days: int = 90
    period: str = "day"
    processes_column: str = "procs"
    wallclock_column: str = "wallclock"
    wallclock_seconds_per_unit: float = 1.0
    memory_column: str = "memory_hwm"
    memory_unit: str = "source units"
    user_column: str = "user"
    platform_column: str = "platform"
    top_users: int = 10
    breakdown: str = "overall"
    status_column: str = "status"
    failed_statuses: tuple[str, ...] = ("failed", "failure", "error", "timeout", "timed_out")
    passed_statuses: tuple[str, ...] = ("passed", "pass", "success", "succeeded", "ok", "completed")

    def __post_init__(self) -> None:
        """Normalize explicit outcome labels without treating arbitrary statuses as passes."""
        if not isinstance(self.status_column, str) or not self.status_column:
            raise ValueError("trends.status_column must be non-empty text")
        for name in ("failed_statuses", "passed_statuses"):
            values = getattr(self, name)
            if (
                not isinstance(values, (list, tuple))
                or not values
                or not all(isinstance(v, str) and v.strip() for v in values)
            ):
                raise ValueError(f"trends.{name} must be a non-empty list of status values")
            object.__setattr__(self, name, tuple(dict.fromkeys(value.strip().lower() for value in values)))
        if set(self.failed_statuses) & set(self.passed_statuses):
            raise ValueError("Failed and passed status values must not overlap")

    @classmethod
    def from_mapping(cls, settings: dict[str, Any]) -> TrendOptions:
        """Validate aggregation intervals, mappings, and wallclock conversion."""
        values = {name: settings.get(name, field.default) for name, field in cls.__dataclass_fields__.items()}
        positive_integer(values["days"], "trends.days")
        positive_integer(values["top_users"], "trends.top_users")
        if values["period"] not in {"day", "week", "month"}:
            raise ValueError("trends.period must be day, week, or month")
        for name in (
            "processes_column",
            "wallclock_column",
            "memory_column",
            "memory_unit",
            "user_column",
            "platform_column",
        ):
            if not isinstance(values[name], str):
                raise ValueError(f"trends.{name} must be text")
        if values["breakdown"] not in {"overall", "platform", "user"}:
            raise ValueError("trends.breakdown must be overall, platform, or user")
        scale = values["wallclock_seconds_per_unit"]
        if isinstance(scale, bool) or not isinstance(scale, int | float) or not math.isfinite(scale) or scale <= 0:
            raise ValueError("trends.wallclock_seconds_per_unit must be positive and finite")
        return cls(**values)


@dataclass
class RecentOverview:
    """Exact counts, bounded recent runs and complete-or-unavailable historical peers."""

    summary: dict[str, Any]
    recent: pd.DataFrame
    cohorts: pd.DataFrame
    daily: pd.DataFrame
    peers: pd.DataFrame | None
    peer_count: int


def recent_overview(
    connection: duckdb.DuckDBPyConnection,
    sources: dict[str, str],
    metrics: list[str],
    *,
    cutoff: pd.Timestamp,
    now: pd.Timestamp,
    limit: int,
    include_modified: bool = False,
) -> RecentOverview:
    """Select recent runs by run timestamp and retain full historical model/version peers."""
    positive_integer(limit, "row limit")
    connection.execute("SET TimeZone = 'UTC'")

    def column(name: str, alias: str = "r") -> str:
        return f"{alias}.{_quote(sources[name])}"

    def recent(alias: str = "r") -> str:
        return f"TRY_CAST({column('date', alias)} AS TIMESTAMPTZ) BETWEEN ? AND ?"

    projection = ", ".join(
        f"{column(name)} AS {_quote(name)}"
        for name in dict.fromkeys(
            ["uid", "name", "model", "version", "date", *(["modified"] if "modified" in sources else []), *metrics]
        )
    )
    model, version = column("model"), column("version")
    window = [cutoff.to_pydatetime(), now.to_pydatetime()]
    result = connection.execute(
        f"SELECT COUNT(*) AS runs, COUNT(DISTINCT {model}) AS models, "
        f"COUNT(DISTINCT {version}) AS versions FROM runs r WHERE {recent()}",
        window,
    )
    summary = dict(zip((item[0] for item in result.description), result.fetchone(), strict=True))
    rows = (
        connection.execute(
            f"SELECT {projection} FROM runs r WHERE {recent()} "
            f"ORDER BY TRY_CAST({column('date')} AS TIMESTAMPTZ) DESC, {column('uid')} LIMIT ?",
            [*window, limit],
        )
        .to_arrow_table()
        .to_pandas()
    )
    cohorts = (
        connection.execute(
            f"SELECT {model} AS model, {version} AS version, COUNT(*) AS recent_runs "
            f"FROM runs r WHERE {recent()} GROUP BY 1, 2 ORDER BY recent_runs DESC, 1, 2 LIMIT 501",
            window,
        )
        .to_arrow_table()
        .to_pandas()
    )
    daily = (
        connection.execute(
            f"SELECT date_trunc('day', TRY_CAST({column('date')} AS TIMESTAMPTZ)) AS day, COUNT(*) AS runs "
            f"FROM runs r WHERE {recent()} GROUP BY 1 ORDER BY 1",
            window,
        )
        .to_arrow_table()
        .to_pandas()
    )

    def unmodified(alias: str) -> str:
        if include_modified or "modified" not in sources:
            return ""
        return f" AND NOT COALESCE(TRY_CAST({column('modified', alias)} AS BOOLEAN), FALSE)"

    peer_where = (
        f"EXISTS (SELECT 1 FROM runs n WHERE {recent('n')} "
        f"AND {column('model', 'n')} = {model} AND {column('version', 'n')} = {version}"
        + unmodified("n")
        + ")"
        + unmodified("r")
        + f" AND TRY_CAST({column('date')} AS TIMESTAMPTZ) <= ?"
    )
    peer_count = int(
        connection.execute(
            f"SELECT COUNT(*) FROM runs r WHERE {peer_where}", [*window, now.to_pydatetime()]
        ).fetchone()[0]
    )
    peers = None
    if summary["runs"] <= limit and peer_count <= limit:
        peers = (
            connection.execute(
                f"SELECT {projection}, ({recent()}) AS _is_recent FROM runs r WHERE {peer_where}",
                [*window, *window, now.to_pydatetime()],
            )
            .to_arrow_table()
            .to_pandas()
        )
    return RecentOverview(summary, rows, cohorts, daily, peers, peer_count)


@dataclass
class TrendOverview:
    """Small aggregates computed from all matching database rows."""

    summary: dict[str, Any]
    periods: pd.DataFrame
    users: pd.DataFrame
    available: dict[str, bool]
    platforms: pd.DataFrame
    breakdowns: pd.DataFrame


def trend_overview(
    connection: duckdb.DuckDBPyConnection,
    sources: dict[str, str],
    options: TrendOptions,
    *,
    cutoff: pd.Timestamp,
    now: pd.Timestamp,
) -> TrendOverview:
    """Aggregate usage without materializing detailed runs or replacing missing usage with zero."""
    connection.execute("SET TimeZone = 'UTC'")

    def source(name: str) -> str:
        return _quote(sources[name]) if name in sources else "NULL"

    def numeric(name: str) -> str:
        return f"TRY_CAST({source(name)} AS DOUBLE)"

    procs = numeric(options.processes_column)
    wallclock = numeric(options.wallclock_column)
    memory = numeric(options.memory_column)
    user = source(options.user_column)
    platform = source(options.platform_column)
    cte = (
        f"WITH normalized AS (SELECT TRY_CAST({source('date')} AS TIMESTAMPTZ) AS stamp, "
        f"{source('model')} AS model, {source('version')} AS version, "
        f"{procs} AS procs, {wallclock} AS wallclock, {memory} AS memory, "
        f"NULLIF(TRIM(CAST({user} AS VARCHAR)), '') AS username, "
        f"NULLIF(TRIM(CAST({platform} AS VARCHAR)), '') AS platform, "
        f"LOWER(NULLIF(TRIM(CAST({source(options.status_column)} AS VARCHAR)), '')) AS run_status FROM runs), "
        "measured AS (SELECT *, "
        f"CASE WHEN isfinite(procs) AND procs >= 1 AND floor(procs) = procs AND isfinite(wallclock) "
        f"AND wallclock >= 0 AND isfinite(procs * wallclock * {float(options.wallclock_seconds_per_unit)!r}) "
        f"THEN procs * wallclock * {float(options.wallclock_seconds_per_unit)!r} / 3600 END AS process_hours, "
        "CASE WHEN isfinite(memory) AND memory >= 0 THEN memory END AS valid_memory, "
        "COALESCE(run_status = ANY(?::VARCHAR[]), FALSE) AS is_failure, "
        "COALESCE(run_status = ANY(?::VARCHAR[]), FALSE) AS is_pass "
        "FROM normalized WHERE stamp BETWEEN ? AND ?) "
    )
    window = [list(options.failed_statuses), list(options.passed_statuses), cutoff.to_pydatetime(), now.to_pydatetime()]
    aggregates = (
        "COUNT(*) AS runs, COUNT(DISTINCT model) AS models, COUNT(DISTINCT version) AS versions, "
        "COUNT(DISTINCT username) AS active_users, COUNT(DISTINCT platform) AS platforms, "
        "SUM(process_hours) AS process_hours, "
        "COUNT(process_hours) AS compute_runs, COUNT(valid_memory) AS memory_runs, "
        "AVG(valid_memory) AS mean_memory, MAX(valid_memory) AS peak_memory, "
        "COUNT(*) FILTER (WHERE username IS NULL) AS unknown_user_runs, "
        "COUNT(*) FILTER (WHERE is_failure OR is_pass) AS status_runs, "
        "COUNT(*) FILTER (WHERE NOT (is_failure OR is_pass)) AS unknown_status_runs, "
        "COUNT(*) FILTER (WHERE model IS NULL OR TRIM(CAST(model AS VARCHAR)) = '') AS missing_model_runs"
    )
    result = connection.execute(cte + "SELECT " + aggregates + " FROM measured", window)
    summary = dict(zip((item[0] for item in result.description), result.fetchone(), strict=True))
    periods = (
        connection.execute(
            cte + f"SELECT date_trunc('{options.period}', stamp) AS period, {aggregates} "
            "FROM measured GROUP BY 1 ORDER BY 1",
            window,
        )
        .to_arrow_table()
        .to_pandas()
    )
    periods = complete_periods(periods, options.period, cutoff, now)

    def shares(dimension: str) -> pd.DataFrame:
        # Pool before summing so all observations contribute to the denominator.
        label = f"COALESCE({dimension}, '(unknown)')"
        return (
            connection.execute(
                cte + f", top_groups AS (SELECT {label} AS label, COUNT(*) AS n FROM measured "
                f"GROUP BY 1 ORDER BY n DESC, label LIMIT {options.top_users}), "
                f"labelled AS (SELECT *, CASE WHEN {label} IN (SELECT label FROM top_groups) "
                f"THEN {label} ELSE 'Other (remaining groups)' END AS group_name FROM measured) "
                f'SELECT group_name AS "{dimension}", COUNT(*) AS runs, '
                "SUM(process_hours) AS process_hours, COUNT(process_hours) AS compute_runs "
                "FROM labelled GROUP BY 1 ORDER BY runs DESC, 1",
                window,
            )
            .to_arrow_table()
            .to_pandas()
        )

    def model_outcomes(prefix: str, table: str, *, grouped: bool = False, whole_window: bool = False) -> pd.DataFrame:
        dimensions = [] if whole_window else [f"date_trunc('{options.period}', stamp) AS period"]
        if grouped:
            dimensions.append('group_name AS "group"')
        projection = ", ".join(dimensions)
        keys = ["period"] if not whole_window else []
        if grouped:
            keys.append('"group"')
        group_keys = ", ".join(keys)
        per_model = (
            prefix
            + ", model_outcomes AS (SELECT "
            + (projection + ", " if projection else "")
            + "model, BOOL_OR(is_failure) AS failed, BOOL_OR(NOT (is_failure OR is_pass)) AS unknown "
            + f"FROM {table} WHERE model IS NOT NULL AND TRIM(CAST(model AS VARCHAR)) <> '' "
            + "GROUP BY "
            + (group_keys + ", " if group_keys else "")
            + "model) "
        )
        query = (
            "SELECT "
            + (group_keys + ", " if group_keys else "")
            + "COUNT(*) AS observed_models, COUNT(*) FILTER (WHERE failed) AS failed_models, "
            "COUNT(*) FILTER (WHERE failed OR NOT unknown) AS assessed_models, "
            "COUNT(*) FILTER (WHERE NOT failed AND unknown) AS unknown_models, "
            "100.0 * COUNT(*) FILTER (WHERE failed) / NULLIF(COUNT(*) FILTER (WHERE failed OR NOT unknown), 0) "
            "AS failed_model_percentage FROM model_outcomes " + ("GROUP BY " + group_keys if group_keys else "")
        )
        return connection.execute(per_model + query, window).to_arrow_table().to_pandas()

    def attach_outcomes(frame: pd.DataFrame, outcomes: pd.DataFrame, keys: list[str]) -> pd.DataFrame:
        outcomes["period"] = pd.to_datetime(outcomes["period"], utc=True)
        result = frame.merge(outcomes, how="left", on=keys)
        for name in ("observed_models", "failed_models", "assessed_models", "unknown_models"):
            result[name] = result[name].fillna(0).astype(int)
        return result

    summary.update(model_outcomes(cte, "measured", whole_window=True).iloc[0].to_dict())
    periods = attach_outcomes(periods, model_outcomes(cte, "measured"), ["period"])
    users = shares("username")
    platforms = shares("platform")
    breakdowns = periods.assign(group="All runs")
    if options.breakdown != "overall":
        dimension = "platform" if options.breakdown == "platform" else "username"
        label = f"COALESCE({dimension}, '(unknown)')"
        grouped_cte = cte + (
            f", top_groups AS (SELECT {label} AS label, COUNT(*) AS n FROM measured "
            f"GROUP BY 1 ORDER BY n DESC, label LIMIT {options.top_users}), "
            f"labelled AS (SELECT *, CASE WHEN {label} IN (SELECT label FROM top_groups) "
            f"THEN {label} ELSE 'Other (remaining groups)' END AS group_name FROM measured) "
        )
        grouped = (
            connection.execute(
                grouped_cte + f"SELECT date_trunc('{options.period}', stamp) AS period, "
                f'group_name AS "group", {aggregates} FROM labelled GROUP BY 1, 2 ORDER BY 2, 1',
                window,
            )
            .to_arrow_table()
            .to_pandas()
        )
        parts = []
        for group, rows in grouped.groupby("group", sort=False):
            parts.append(complete_periods(rows.drop(columns="group"), options.period, cutoff, now).assign(group=group))
        if parts:
            # Classify distinct models after pooling Other, so a model is never counted twice.
            raw_breakdowns = pd.concat(parts, ignore_index=True)
            breakdowns = attach_outcomes(
                raw_breakdowns, model_outcomes(grouped_cte, "labelled", grouped=True), ["period", "group"]
            )
        else:
            breakdowns = periods.assign(group="All runs")
    available = {
        "compute": options.processes_column in sources and options.wallclock_column in sources,
        "memory": options.memory_column in sources,
        "user": options.user_column in sources,
        "platform": options.platform_column in sources,
        "status": options.status_column in sources,
    }
    return TrendOverview(summary, periods, users, available, platforms, breakdowns)
