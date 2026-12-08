"""Generate a reproducible synthetic DuckDB database for the dashboard.

Run from the repository root with:
    uv run python examples/generate_database.py --output /tmp/qa-tool-demo.duckdb
"""

from __future__ import annotations

import argparse
import random
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

import duckdb
import pandas as pd

MODELS = {"H2": 0.084, "He": 0.166, "Ar": 1.664, "CO2": 1.842, "N2": 1.165, "Xe": 5.475}
VERSIONS = ("v1.0.0", "v1.1.0", "v1.2.0", "v2.0.0", "v2.1.0", "v2.2.0")
PLATFORMS = ("demo-cpu", "demo-highmem", "demo-mpi", "demo-workstation")
USERS = ("demo-alice", "demo-bob", "demo-charlie", "demo-ci")


def generate_runs(
    count: int = 10_000,
    *,
    seed: int = 42,
    days: int = 90,
    end: datetime | None = None,
) -> pd.DataFrame:
    """Create comparable repeated cohorts, resource metadata and labelled synthetic anomalies.

    Wallclock/runtime are seconds, procs is a total process count, and memory_hwm
    is per-job MiB. The same seed and end timestamp reproduce every row.
    """
    if count < 1 or days < 1:
        raise ValueError("Run count and days must be positive")
    end = end or datetime.now(UTC).replace(microsecond=0)
    if end.tzinfo is None:
        end = end.replace(tzinfo=UTC)
    end = end.astimezone(UTC)
    rng = random.Random(seed)
    outcome_rng = random.Random(seed + 1)
    models = list(MODELS)
    rows = []
    for index in range(count):
        model_index = index % len(models)
        version_index = index // len(models) % len(VERSIONS)
        cohort = model_index + len(models) * version_index
        platform_index = cohort % len(PLATFORMS)
        model = models[model_index]
        wallclock = max(1.0, (180 + 25 * model_index) * (1 + 0.02 * version_index) * rng.lognormvariate(0, 0.08))
        memory = max(1.0, (1024 + model_index * 256) * rng.lognormvariate(0, 0.06))
        density = max(0.001, MODELS[model] * (1 + rng.gauss(0, 0.008)))
        error = max(0.00001, 0.01 * rng.lognormvariate(0, 0.12))
        anomaly = "none"
        # Spread intentional anomalies across cohorts rather than flagging every repeat of one cohort.
        if index > len(models) * len(VERSIONS) and index % 97 == 0:
            anomaly = ("wallclock", "memory_hwm", "error")[(index // 97) % 3]
            if anomaly == "wallclock":
                wallclock *= 8
            elif anomaly == "memory_hwm":
                memory *= 5
            else:
                error *= 12
        # Include some known recent rows even for a small dataset; never generate future timestamps.
        age_seconds = rng.randrange(min(days, 7) * 86400) if index % 10 == 0 else rng.randrange(days * 86400)
        date = end - timedelta(seconds=age_seconds)
        version = VERSIONS[version_index]
        uid = str(uuid5(NAMESPACE_URL, f"qa-tool-demo/{seed}/{index}"))
        # A separate random stream preserves the metric/anomaly generation sequence.
        failure_probability = (0.01, 0.025, 0.035, 0.015)[platform_index]
        if platform_index == 2 and age_seconds < 7 * 86400:
            failure_probability = 0.15
        outcome = outcome_rng.random()
        status = None if outcome < 0.01 else "failed" if outcome < 0.01 + failure_probability else "passed"
        rows.append(
            {
                "uid": uid,
                "name": f"{model}-{version}-{index:06d}",
                "model": model,
                "version": version,
                "date": date,
                "modified": False,
                "density": density,
                "velocity": max(0.0, rng.gauss(0.1, 0.01)),
                "error": error,
                "runtime": wallclock,
                "wallclock": wallclock,
                "procs": (8, 16, 32, 4)[platform_index],
                "memory_hwm": memory,
                "user": rng.choices(USERS, weights=(4, 3, 2, 1))[0],
                "platform": PLATFORMS[platform_index],
                "status": status,
                "synthetic_outlier": anomaly,
            }
        )
    return pd.DataFrame(rows)


def write_database(runs: pd.DataFrame, output: Path, *, force: bool = False) -> None:
    """Publish a complete example database; refuse to replace data without an explicit flag."""
    if output.exists() and not force:
        raise FileExistsError(f"Database already exists: {output}. Choose another output or pass --force.")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".qa-tool-demo-", dir=output.parent) as temporary:
        staged = Path(temporary) / "runs.duckdb"
        with duckdb.connect(str(staged)) as connection:
            connection.register("generated_runs", runs)
            connection.execute("CREATE TABLE runs AS SELECT * FROM generated_runs")
            connection.execute('CREATE UNIQUE INDEX runs_uid ON runs ("uid")')
            connection.execute("""CREATE TABLE run_summary AS SELECT CURRENT_TIMESTAMP AS refreshed_at,
                COUNT(*) AS run_count, COUNT(DISTINCT model) AS model_count,
                COUNT(DISTINCT version) AS version_count, AVG(runtime) AS mean_runtime,
                AVG(memory_hwm) AS mean_memory_hwm FROM runs""")
        if force:
            staged.replace(output)
        else:
            # Exclusive atomic publication also protects against another generator winning a race.
            output.hardlink_to(staged)


def main() -> None:
    """Generate an example database with explicit output and reproducibility controls."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path(__file__).with_name("runs.duckdb"))
    parser.add_argument("--runs", type=int, default=10_000)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--days", type=int, default=90)
    parser.add_argument("--end", type=datetime.fromisoformat, help="ISO run-window end; defaults to current UTC time.")
    parser.add_argument("--force", action="store_true", help="Explicitly replace an existing output database.")
    args = parser.parse_args()
    try:
        runs = generate_runs(args.runs, seed=args.seed, days=args.days, end=args.end)
        write_database(runs, args.output, force=args.force)
    except (ValueError, OSError) as error:
        parser.error(str(error))
    print(f"Created {len(runs):,} synthetic runs in {args.output}")
    print("Trend fields: wallclock (seconds), procs, memory_hwm (MiB per job), user, platform, status.")
    print("No artifact files are generated. synthetic_outlier labels deliberately injected metric anomalies.")


if __name__ == "__main__":
    main()
