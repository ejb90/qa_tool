# Activity and trends

Both tabs use the stored **run timestamp** (`date`), not ingestion time.
Windows end at the current UTC minute; future timestamps are excluded.
Timestamps without an offset are interpreted as UTC. These overview tabs have
their own TOML time windows and do not use the other tabs' sidebar date filters.
Refresh database clears their cached data as well as the ordinary run caches.

## What's New

```toml
[whats_new]
days = 7
threshold = 3.5
minimum_samples = 5
metrics = []
include_modified = false
```

`days` must be a positive integer. The tab shows exact recent-run, model, and
version counts, a daily run chart, model/version coverage, and recent unusual
runs. The metadata `date` controls membership in this window, including runs
ingested later with older timestamps.

An empty `metrics` list screens all numeric parameters. To select specific
ones, use e.g. `metrics = ["error", "wallclock", "memory_hwm"]`. A run is a
candidate if **any one** selected parameter is flagged. The overview uses the
same median/MAD screening as [Outlier Runs](outliers.md). Only recent runs are
reported as candidates, but their baselines include complete historical peers
of the same model and version through the window's end. Modified runs are
excluded from screening by default but still contribute to the recent-data
counts. Zero-spread review candidates and runs without standardized scores
are reported separately; they are not automatically judged normal.

Detailed rows are bounded by `[database].max_query_rows`. Summary counts are
exact. If the recent rows or their historical peer pool exceed that bound,
the outlier overview is explicitly unavailable rather than scoring a truncated
baseline. Links still open an individual model/version in Outlier Runs or an
exact UID in Run Detail. The tab displays up to 100 candidates, 200 recent
runs, and 500 recent cohorts; downloads contain the bounded recent selection
and complete recent screening results when available.

## Trends

```toml
[trends]
days = 90
period = "day"  # day, week, or month; also selectable in the page
processes_column = "procs"
wallclock_column = "wallclock"
wallclock_seconds_per_unit = 1.0
memory_column = "memory_hwm"
memory_unit = "MiB"
user_column = "user"
platform_column = "platform"
top_users = 10
```

The tab aggregates **all** matching rows in DuckDB, independent of the
detailed analytical row limit. One main plot is controlled by **Metric**,
**Break down by**, and **Group by**. Choose runs, active models/versions,
known users, active platforms, allocated process-hours, or mean/peak memory HWM
when the corresponding metadata is available. Runs and process-hours use
stacked bars; distinct counts and memory statistics use lines. The user and
platform share charts and CSV downloads remain separate below the main plot. Model counts describe models active in
each period, not cumulative model growth. User/platform tables include run
counts and process-hours where available; the displayed top groups are ranked
by run count. CSV downloads expose period, user, and platform data, including pooled remaining groups.
Periods without runs are shown as zero activity. Periods with runs but no
valid compute measurements retain unknown compute values. Partial weeks/months
at the window's edges contain only runs inside the window.

Compute requires a finite positive integer process count and finite
non-negative wallclock in the same run:

```text
allocated process-hours = procs * wallclock * wallclock_seconds_per_unit / 3600
```

This describes allocation, not actual CPU utilization or measured CPU time.
Missing or invalid pairs contribute no compute observation, and coverage
counts make that exclusion visible. A bucket with no valid pairs has unknown
compute usage, not zero. Memory is summarized only from finite non-negative
values. Units are taken from the data and labelled with `memory_unit`; the
label does not rescale values or infer per-process/job semantics.

Missing columns disable their own charts with an explanation while ordinary
activity counts remain available. Blank or missing users/platforms appear as
`(unknown)` in group tables; unknown users are excluded from distinct-user
counts. No user identity is inferred from the service account. Supply the
optional [trend metadata fields during ingestion](ingestion.md#metadata-for-compute-user-and-platform-trends).

Set `[tabs].whats_new = false` or `[tabs].trends = false` to hide either tab.

### Break down trends by platform or user

Choose **Break down by: Overall, Platform, or User**. Platform/user modes show
the selected metric in one time-series plot. The controls appear when the corresponding
metadata column is available. The overall summary cards retain whole-window
totals. Set `[trends].breakdown = "platform"` or `"user"` for a different default.

The top `[trends].top_users` groups by run count are shown individually; every
remaining group is pooled into **Other (remaining groups)** and contributes to
the charts and breakdown CSV. Missing attribution appears as `(unknown)`.
Run counts and compute usage reconcile with the overall totals; distinct-model
and distinct-user counts across groups need not sum to the overall distinct
count. Memory lines describe each group's own observations. Empty periods and
missing measurements retain the same zero-versus-unknown distinction as the
overall view.

### User and platform shares

Two donut charts show each user's and platform's share over the full selected
TOML timeframe. **Share measured by** switches between run count and allocated
process-hours when positive compute usage is available. Compute percentages
use measured process-hours only; the compute coverage count shows how many
runs contributed. Missing attribution appears as `(unknown)`, and groups beyond
`top_users` are pooled into **Other (remaining groups)** so shares retain all
runs and measured usage. Totals and CSV downloads include the same pooled groups.

Choose **Platform** or **User** under **Break down by** to see stacked bars of
runs and allocated process-hours per day, week, or month. Distinct-count and
memory metrics remain separate lines because they are not additive across groups.

### Model failure rates and platform robustness

Select **Metric: Failing models (%)**, **Break down by: Platform**, and a daily,
weekly, or monthly **Group by** to track model reliability over time. This uses
run outcomes in a status field, independently of regression policies or metrics.

For each time bucket and group, each distinct model counts once across all its
versions. A model **fails if any run failed**. With no failures, a model passes
only if **all** its runs have recognised passing statuses; otherwise its outcome
is unknown. The plotted percentage is `100 * failed_models / assessed_models`,
where assessed models are failed or passed models. Missing model identifiers
are excluded from model counts. Empty or entirely unknown buckets are gaps,
not 0% failures. Hover shows failed, assessed, unknown and observed model counts.
CSV downloads include those counts and percentages. Unknown status coverage
and runs without model identifiers are shown below the controls.

Use **Run status mapping** to select your status column and enter failed and
passed values, or configure the defaults in TOML:

```toml
[trends]
status_column = "status"
failed_statuses = ["failed", "failure", "error", "timeout", "timed_out"]
passed_statuses = ["passed", "pass", "success", "succeeded", "ok", "completed"]
```

Matching ignores case and surrounding spaces. All other values, including
running, cancelled, blanks and missing values, are unknown unless explicitly
mapped. Failure/pass lists must be non-empty and disjoint. Boolean fields and
exit codes can also be mapped by their text values (for example `"true"`/`"false"`
or `"0"`/`"1"`); codes not listed remain unknown. Web edits apply to the current
session; TOML stores the deployment defaults.

A model failing anywhere within **Other (remaining groups)** is counted once in
that pooled group, even if it ran on multiple platforms. Overall and grouped
rates are calculated from distinct model outcomes, never by averaging platform
percentages. Wider buckets and more repeats increase the chance of observing
at least one failure, so compare periods with similar run coverage.
