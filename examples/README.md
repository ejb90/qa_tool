# Examples

Explore the current database in the [hosted Streamlit demo](https://apptool-kgot2gkatwwj5qzxn5esrm.streamlit.app/), or run the same example locally from `examples/runs.duckdb`.

The `sample-run` directory contains the smallest useful ingestion example. From
the repository root, ingest it into the default `runs.duckdb` database:

```bash
uv run qa-tool ingest examples/sample-run
```

Inspect the result from the terminal or start the web application:

```bash
uv run qa-tool report models h2 --metric density
uv run qa-tool serve
```

After starting the web application, open the Streamlit dashboard at
<http://localhost:8501>. When a root `runs.duckdb` does not exist in a repository checkout, the dashboard opens `examples/runs-new.duckdb` when available, falling back to `examples/runs.duckdb`. A root database created by ingestion always takes precedence.

Copy the directory when experimenting with additional metadata fields or
artifact files. QA Tool adds new scalar metadata fields to the DuckDB schema as
they are encountered.

## Generate a fresh demo database

The maintained generator is `examples/generate_database.py`. It creates
repeatable model/version cohorts with `wallclock` (seconds), `procs` (total
processes), `memory_hwm` (per-job MiB), `user`, and `platform`. `runtime` is kept
as an alias of `wallclock` for the existing plots. Users/platforms are synthetic;
no scheduler or account data is read. It also includes a few deliberately
unusual wallclock, memory, or error values labelled by `synthetic_outlier`.

Generate a separate database without replacing the checked-in example:

```bash
uv run python examples/generate_database.py --output /tmp/qa-tool-demo.duckdb
```

Defaults are 10,000 runs over the preceding 90 days, ending at the current UTC
time. Some runs are deliberately recent so What's New has data to display.
For reproducible timestamps and values, supply a fixed seed and window end:

```bash
uv run python examples/generate_database.py \
  --output /tmp/qa-tool-demo-fixed.duckdb \
  --runs 10000 --seed 42 --days 90 --end 2026-12-07T12:00:00+00:00
```

Point dashboard settings at the generated file and label its memory units:

```toml
[database]
path = "/tmp/qa-tool-demo.duckdb"

[trends]
memory_unit = "MiB"
```

The generator builds both `runs` and `run_summary`, uses unique deterministic
UIDs, and refuses to overwrite an existing file unless `--force` is passed.
To deliberately regenerate the tracked `examples/runs.duckdb`, run
`uv run python examples/generate_database.py --force` from the repository root.
This replaces its contents, so review the resulting database change before
committing. Artifact files are not generated.

A separate freshly generated database is available locally as
`examples/runs-new.duckdb`; `examples/runs.duckdb` remains intact. To run the new
one with memory labelled in MiB and platform breakdowns selected by default:

```bash
uv run qa-tool serve --settings examples/demo-settings.toml
```

The generator also includes a `status` field (`passed`, `failed`, or missing).
Synthetic failure rates vary by platform, with a recent increase on `demo-mpi`,
so **Trends → Failing models (%) → Platform** demonstrates model reliability
alongside status coverage. These outcomes are independent of metric outlier
labels and do not represent real platform reliability.
