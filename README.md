# QA Tool

[![Tests](https://github.com/ejb90/qa_tool/actions/workflows/test.yml/badge.svg)](https://github.com/ejb90/qa_tool/actions/workflows/test.yml)
[![Documentation](https://github.com/ejb90/qa_tool/actions/workflows/pages.yml/badge.svg)](https://ejb90.github.io/qa_tool/)
[![PyPI](https://img.shields.io/pypi/v/qa-tool)](https://pypi.org/project/qa-tool/)
[![Python versions](https://img.shields.io/pypi/pyversions/qa-tool)](https://pypi.org/project/qa-tool/)
[![License](https://img.shields.io/github/license/ejb90/qa_tool)](LICENSE.md)

**[Read the documentation on GitHub Pages](https://ejb90.github.io/qa_tool/)**

The Read the Docs site is not live. Use GitHub Pages for the published documentation.

QA Tool collects run metadata in DuckDB and exposes it through a Streamlit dashboard and a Rich command-line interface. It is designed for regression and quality-assurance results that have scalar metadata plus optional artifact files such as Parquet time series.

## Capabilities

- ingest JSON metadata from artifact directories or tar archives into an evolving DuckDB schema
- browse, filter, and download run data in Streamlit
- compare versions, models, arbitrary collections, or individual runs
- create Plotly trends, CDFs, difference charts, and donut charts
- preserve comparisons as checksummed, self-contained HTML/CSV/Parquet snapshots
- export ordinary reports as interactive HTML, CSV, and Parquet by default
- export static PNG files through an optional Kaleido installation

## Install

```bash
pip install qa-tool
# or
uv tool install qa-tool
```

Optional extras:

```bash
pip install "qa-tool[png]"   # Static Plotly PNG export
pip install "qa-tool[docs]"  # Build this MkDocs site
```

See the [installation guide](https://ejb90.github.io/qa_tool/installation/) for uv development setup and combined extras.

## Quick start

The repository includes a minimal input in `examples/sample-run`. Ingest it directly:

```bash
qa-tool ingest examples/sample-run
```

Or create your own `store/my-run/metadata.json`:

```json
{
  "uid": "run-001",
  "model": "h2",
  "version": "v1.0.0",
  "date": "2026-11-17T12:00:00Z",
  "density": 1.41
}
```

Ingest it. The command creates `runs.duckdb` and its tables when they do not already exist:

```bash
qa-tool ingest store/my-run
```

Open the dashboard:

```bash
qa-tool serve
```

Open the Streamlit dashboard at <http://localhost:8501>.

Or create a terminal report and export files:

```bash
qa-tool report models h2 --metric density
```

Create a durable comparison snapshot:

```bash
qa-tool compare runs run-001 run-002
qa-tool archive list
```

## Docker Swarm

The repository includes a Harbor-ready `Dockerfile`, a `swarm-compose.yml`
stack definition, and a deploy-time settings file. The image contains the
application only; Swarm mounts the DuckDB database and artifact store from a
shared filesystem at runtime. See the
[deployment guide](https://ejb90.github.io/qa_tool/deployment/) for
the storage layout, build and push commands, first-deployment runbook, health
checks, upgrades, and the safe local-ingestion workflow. The checked-in stack
does not publish an unauthenticated application port; production access goes
through an LDAP-authenticated reverse proxy on a private Swarm network.

## Documentation

- [Getting started](https://ejb90.github.io/qa_tool/getting-started/)
- [Data ingestion](https://ejb90.github.io/qa_tool/ingestion/)
- [Configuration](https://ejb90.github.io/qa_tool/configuration/)
- [Command line](https://ejb90.github.io/qa_tool/cli/)
- [Plots and exports](https://ejb90.github.io/qa_tool/plotting/)
- [Comparison archives](https://ejb90.github.io/qa_tool/comparison-archives/)
- [Web application](https://ejb90.github.io/qa_tool/web-app/)
- [Deployment](https://ejb90.github.io/qa_tool/deployment/)
- [Python API](https://ejb90.github.io/qa_tool/api/)

The complete manual is built with MkDocs and published on [GitHub Pages](https://ejb90.github.io/qa_tool/).

## Development

```bash
uv sync --group dev --extra docs
uv run ruff check .
uv run ruff format --check .
uv run pytest
uv run mkdocs build --strict
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for the full release checks.
