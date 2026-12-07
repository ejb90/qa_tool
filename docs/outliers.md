# Outlier runs

Open **Outlier Runs** to ask: within this model and version, is any individual
run unusually high or low in **any one parameter**?

From **Models**, select the plot model and an **Outlier version**, then click
**Inspect outliers / box plots** below the trend chart. From **Versions**, select
the CDF version and an **Outlier model**, then use the same link below the CDF.
Both links open this page with the exact model/version selected. You can also
open **Outlier Runs** directly.

1. Choose **Peer model** and **Peer version**. The database query selects this
   cohort before applying the analytical row limit. Shared date filters apply.
2. Choose the numeric parameters to screen (up to 20 at a time). One flagged
   parameter is enough to include a run; multiple flags are not required.
3. Set the absolute modified z-score threshold (default 3.5) and minimum valid
   runs per parameter (default five). Modified runs are excluded unless enabled.
4. Inspect the ranked runs and their per-parameter evidence, then choose
   **Open Run Detail** to inspect the exact run and its artifacts.

## Scoring and evidence

Each parameter is scored independently within its model/version group:

```text
median = median(finite peer values)
MAD = median(abs(finite peer values - median))
modified z = 0.67448975 * (run value - median) / MAD
```

Both unusually high and unusually low values are screened. A run is an outlier
candidate when the absolute score exceeds the threshold in any selected
parameter. The exact boundary is not flagged. The median and MAD are less
sensitive to extreme observations than the mean and standard deviation.
The default cutoff follows the
[NIST description of modified z-score screening](https://itl.nist.gov/div898/handbook/eda/section3/eda35h.htm).

The peer count includes the run being screened. Nulls and infinities do not
contribute to the baseline or count. Parameters below the minimum count are
marked **insufficient**, rather than assumed normal. With zero MAD there is
no meaningful standardized distance: values equal to the median are **tied**;
values differing from it are **review** candidates without a score. A tiny
absolute difference can trigger zero-spread review, so inspect its size in the
original units. Numerically undefined baselines are marked **unscorable**.

The table ranks runs by their largest absolute score across selected
parameters, with affected-parameter counts as tie-breakers. It shows the first
500 matching runs; CSV downloads include every scored observation and the
complete ranking. Review candidates with no score are listed separately from
scored outliers through their review counts and parameter names.

## Visual investigation

- The **run-by-parameter heatmap** shows up to 30 ranked runs. Signed scores
  distinguish low from high observations, colours saturate at ±8, and hover
  details retain raw values, peer statistics, and uncapped scores. Grey cells
  have no standardized score and carry their evidence status.
- The **distribution plot** shows one parameter in its original units, with
  outliers and zero-spread review candidates highlighted. Box statistics use
  every finite observation. For responsiveness, points are limited to 2,000
  other observations and 1,000 candidates. Box whiskers follow the ordinary
  box-plot convention; highlighted candidates follow the MAD rule above.
- **Run Detail** links use `?view=run_detail&run=UID` and an exact, bound UID
  query, independent of shared filters and the recent-run window. Choose
  **Browse filtered runs** to return to ordinary filtered browsing.

Outlier screening never edits, deletes, or automatically fails runs. It is a
heuristic for investigation, not a probability or a correction for checking
many parameters. It does not detect every unusual combination of individually
ordinary values. Compare like-for-like runs: different hardware or execution
settings can form legitimate separate populations even for the same model
and version. No flagged runs does not prove correctness.

If the selected cohort exceeds `[database].max_query_rows`, narrow the date
range before scoring. A truncated cohort cannot produce an outlier assessment.
Disable the page with `[tabs].outliers = false` if required.
