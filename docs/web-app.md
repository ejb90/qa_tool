# Web application

Run the dashboard with:

```bash
qa-tool serve
```

## Hosted example

Try the [hosted Streamlit demo](https://apptool-kgot2gkatwwj5qzxn5esrm.streamlit.app/) with the example database.
The screenshots below were captured from the hosted app on 7 December 2026.
Open each linked view to explore it interactively.

| [Overview](https://apptool-kgot2gkatwwj5qzxn5esrm.streamlit.app/?view=overview) | [All Runs](https://apptool-kgot2gkatwwj5qzxn5esrm.streamlit.app/?view=all_runs) | [Pie Charts](https://apptool-kgot2gkatwwj5qzxn5esrm.streamlit.app/?view=pie_charts) |
| --- | --- | --- |
| ![Hosted overview with stored run, version, and model counts](assets/streamlit-hosted-overview.jpg){ loading=lazy } | ![Hosted run browser with search, pagination, and example rows](assets/streamlit-hosted-all-runs.jpg){ loading=lazy } | ![Hosted donut chart showing run counts by model](assets/streamlit-hosted-pie-chart.jpg){ loading=lazy } |

## Trust and access model

QA Tool is intended for trusted local or internal networks. An administrator
or controlled CI job owns the settings, starts the service, runs ingestion,
and publishes the DuckDB database and artifacts. Dashboard users do not run
ingestion and the web application does not write to the runs database.

The web application has no built-in user accounts, authentication, or
per-user authorization. Restrict access through network placement and, where
the internal environment requires individual authentication, an external
reverse proxy or access gateway. A deployment that is reachable across an
untrusted network must add TLS and authentication at that boundary; exposing
QA Tool directly to the public internet is outside the supported trust model.

Trusted dashboard users can inspect the configured run data and artifacts,
perform comparisons, save regression policy revisions to `[policies].save_path`,
and save comparison snapshots to the shared comparison archive. Policy saving
requires write access to the policy directory. Snapshot saving requires the service process to have write access to
`[archive].save_path`; it does not grant users write access to DuckDB or the
artifact store. Saved comparisons are visible to every dashboard user who can
read the configured archive search paths. They are not private per-user
records.

## Run in Docker

Build the image from the repository root, then mount the DuckDB database and
artifact directory into the paths configured by the default settings:

```bash
docker build -t qa-tool .
docker run --rm -p 8501:8501 \
  -v "$PWD/runs.duckdb:/app/runs.duckdb" \
  -v "$PWD/store:/app/store:ro" \
  qa-tool
```

The dashboard is available at <http://localhost:8501>. `runs.duckdb` is
mounted read/write so it can also be updated by ingestion commands; `store` is
mounted read-only because the dashboard only reads artifacts. The Docker image
does not contain run data.

The Dockerfile defaults to `ghcr.io/astral-sh/uv:python3.13-bookworm-slim`.
Organizations using Harbor can point the build at an internal mirrored image:

```bash
docker build \
  --build-arg BASE_IMAGE=harbor.example.com/base/uv:python3.13-bookworm-slim \
  -t qa-tool .
```

Use the Harbor repository and tag supplied by your organization in place of
the example path.

![Overview splash page with stored summary quantities and navigation cards](assets/webapp-overview.png){ loading=lazy }

Pass a settings override as usual:

```bash
qa-tool serve --settings settings.toml
```

See [Configuration](configuration.md) for database paths, column mappings, enabled tabs, summaries, and plot sizing. Additional Streamlit arguments can be passed after `--`, for example `qa-tool serve -- --server.port=8600`.

Pickle artifact previews are disabled by default because deserializing a pickle can execute arbitrary Python code on the dashboard server. For a local dashboard containing only artifacts you trust, enable them explicitly:

```bash
qa-tool serve --allow-unsafe-pickle
```

The option forces Streamlit to bind to `127.0.0.1` and rejects an explicitly public server address. Do not use it for a hosted or shared dashboard. Without it, pickle artifacts can be downloaded but are never loaded by the web application.

## Navigation and loading

The top tabs remain available on every page. The **Overview** splash page shows only stored summary quantities and navigation cards. Detailed runs are loaded only after you open another tab, keeping the initial page responsive even for a large database.

Database-backed pages inspect the schema first, project only the columns needed by the active view, and apply the shared filters in DuckDB. **All Runs** uses database-backed pagination rather than loading the complete table. Other analytical views materialize at most `[database].max_query_rows` rows and warn when the filtered selection is larger; summary cards still use exact database-side aggregates. The supported representative target is one million run rows with the default 50,000-row analytical window.

Every view has a stable URL using its configuration key, for example:

```text
https://qa.example.org/?view=all_runs
https://qa.example.org/?view=compare_versions
https://qa.example.org/?view=saved_comparisons
```

Changing tabs updates the browser address, so copy that address to link another user directly to the current view. Disabled or unknown views fall back to the first enabled tab.

Database-backed views show the resolved data revision, modification time, size, and cache TTL. Use **Refresh database** to clear only cached runs and stored summaries and reload the current revision immediately. The dashboard otherwise detects promoted snapshots from the resolved file identity and uses the configured TTL as a bounded-staleness fallback.

## Main pages

| Page | What it provides |
| --- | --- |
| What's New | Recent run timestamps, affected models/versions, and recent outlier candidates against historical peers. |
| Trends | Process-hours, memory HWM, model/user counts, and platform activity over time. |
| Overview | Stored `run_summary` quantities and quick links. |
| All Runs | Filtered raw run table, configurable column order, and downloads. |
| Versions | Per-version model tables, version metric plots, and CDFs. |
| Models | Per-model version tables and per-model trend plots. |
| Compare Versions | Model-by-model differences between two versions. |
| Compare Collection | Select two collections by arbitrary metadata fields and compare them. |
| Compare Run | Scalar and artifact-level comparison of two individual runs. |
| Pie Charts | Run-count or metric-total donut charts by model or version. |
| Run Detail | Artifact inspection and Parquet time-series plots. |
| Outlier Runs | Find individual runs unusual in any selected parameter within one model/version cohort. |
| Regression Policies | Edit per-parameter tolerances, save policy revisions, preview gates, and preserve evaluated evidence. |
| Saved Comparisons | Verify, inspect, and download comparison snapshots without recalculating from DuckDB. |

??? example "Example analysis paths"

    - To investigate a release regression, open **Compare Versions**, choose the earlier release as the base, select the candidate release, and preserve the result.
    - To isolate an environmental change, open **Compare Collection** and select rows by branch, scheduler, queue, date window, or another metadata field.
    - To inspect a single outlier, open **Compare Run** for scalar and shared Parquet-series differences, then use **Run Detail** to browse its remaining artifacts.
    - To revisit a decision after the live database changes, open **Saved Comparisons** and select the immutable snapshot ID.

The Pie Charts view turns the current filtered runs into a model- or version-based donut chart:

![Web app pie chart showing the filtered run count by model](assets/webapp-pie-chart.png){ loading=lazy }

Compare Versions presents base/test means and standard deviations, percentage differences, and percentage uncertainty alongside the selected metrics:

![Web app version comparison table with model percentage differences and standard deviations](assets/webapp-compare-versions.png){ loading=lazy }

## Activity

**What's New** uses `[whats_new].days` to highlight recent run timestamps and
unusual recent runs. **Trends** aggregates usage and activity from all matching
rows, with optional metadata mappings for compute, memory, user, and platform.
See [Activity tabs](activity.md) and the
[trend metadata ingestion contract](ingestion.md#metadata-for-compute-user-and-platform-trends).

## Outlier runs

Open **Outlier Runs** to screen any selected metric against model/version
peers using median/MAD scores. It includes ranked candidates, per-run evidence,
a run-by-parameter heatmap, a distribution plot, CSV downloads, and exact
Run Detail links. A single unusual parameter is enough to flag a run. See
[Outlier runs](outliers.md) for thresholds, evidence requirements, and limitations.

## Heatmaps

**Compare Versions**, **Compare Collection**, and **Regression Policies**
include policy-based regression heatmaps. **Models** and **Versions** also
provide a **Model coverage and stability** section with model-by-version
coverage counts and policy pass rates against a chosen reference version.
Sample thresholds keep insufficient evidence grey. See
[Regression heatmaps](regression-gates.md#regression-heatmaps) for colour scales,
reference selection, sample requirements, and interpretation.

## Filters and downloads

Run analysis pages expose shared model, version, date, and metric filters. Under **Filter by run fields**, select any additional columns and enter text to match their values. Matching is case-insensitive and uses the text representation of each value; multiple field filters are combined, and null values do not match. An empty text box imposes no restriction. If a `step` column exists, its dedicated selector can narrow the cohort to one step. These filters apply before model and version averages are calculated. Direct run links resolve their requested run independently, and What’s New and Trends use their own time windows. The All Runs tab can download the current bounded page as CSV, JSON, or a pandas pickle. Choose the table's columns and order in `[tables.all_runs].columns`.

![All Runs page with shared sidebar filters and detailed run table](assets/webapp-all-runs.png){ loading=lazy }

See [Regression gates](regression-gates.md#configure-policies-in-the-web-application) for policy editing and evaluation.

## Preserve comparisons

The three comparison pages include a collapsed **Preserve this comparison** section below their results. Saving records the complete selected database rows, calculated table, standalone report, manifest, and checksums in `[archive].save_path`. **Compare Run** additionally copies the resolved local artifact directories so its detailed source data remains available; the CLI run comparison does the same.

After saving, download the complete snapshot as a ZIP or open **Saved Comparisons** to verify and inspect it. The browser address is updated to a durable link such as `https://qa.example.org/?view=saved_comparisons&comparison=a8c41f92de10`; opening that link selects the Saved Comparisons tab and snapshot automatically. Copy the address to share the result with another trusted user of the hosted app. The shorter form containing only `?comparison=...` also works.

The snapshot's `created_by` value is the operating-system account running the
QA Tool service. Because QA Tool does not identify web users, this field does
not identify the individual who clicked **Save comparison**. Use an external
authenticated proxy with access logs if individual attribution is required.

The page merges all configured `[archive].search_paths`, so local and shared archives can be browsed together. It reads snapshots rather than recalculating against the current database and remains available when the configured DuckDB file is absent. The receiving app instance must be able to read the linked snapshot; the URL contains its ID, not the archived data. Detailed manifests and input rows remain collapsed until requested. See [Comparison archives](comparison-archives.md) for the format and CLI recovery commands.

## Artifacts

The app resolves database-provided artifact locations only beneath the configured `artifact_root`; without that approved root, local artifact inspection is disabled. Parquet files with a time-like column are plotted as time series. Archive artifacts are validated against configured member, file, and expanded-size limits before being unpacked into a temporary location. Directory scans, rendered rows, and plotted points are also bounded. See [Artifact trust boundary and limits](configuration.md#artifact-trust-boundary-and-limits). Pickle files inside directories or archives follow the same disabled-by-default policy as standalone pickle artifacts.

!!! note

    Interactive artifact inspection remains web-only. The CLI can compare individual scalar run metadata and create a recoverable snapshot, but it does not render every artifact type in the terminal.
