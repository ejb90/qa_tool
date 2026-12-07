# Regression gates

Regression gates turn an existing QA Tool comparison into a versioned CI
policy. Every invocation emits standard JUnit XML, preserves the selected run
rows and evaluated policy in a comparison snapshot, and returns an exit code
that distinguishes a regression from an invalid invocation.

## Configure policies in the web application

Open **Regression Policies** (or `?view=regression_policies`). Every numeric
parameter has its own row: enable **Check**, select `increase`, `decrease`,
or `either`, and enter an absolute tolerance, percentage tolerance, or both.
Blank tolerances are disabled; a zero tolerance permits no change in the
selected direction. At least one parameter and one tolerance per enabled
parameter are required. The editor uses the same validation and evaluation
rules as the CLI.

Download the validated policy as TOML for use in CI, or enter a policy name
and choose **Save policy revision**. **Load policy revision** reloads a saved
policy for further editing. Each save creates a new immutable revision;
it never overwrites an earlier policy. Saved rules for parameters absent
from the current database remain visible and must be disabled before preview.

Under **Preview regression results**, choose two versions or build two
collections using a metadata parameter and the existing collection filters.
The preview updates automatically and shows pass/fail cases, means, changes,
and effective allowances. Shared model, version, and date filters apply.
The editor includes every numeric parameter independently of the sidebar's
Table metrics selection. If the filtered data exceeds the analytical row
limit, narrow the filters before evaluating; partial selections are blocked.
Non-finite means and selections without common models cannot be evaluated.

Download results as standard JUnit XML, or choose **Preserve evaluated
comparison** to save the selected runs, calculated comparison, exact evaluated
TOML, JUnit XML, HTML report, and checksums in a comparison snapshot. The saved
snapshot can be downloaded as ZIP or opened in **Saved Comparisons**, which
shows gate status and provides the evaluated policy and JUnit downloads.
Later policy edits do not change this evidence. Previews alone do not create
snapshots; preserve any evaluation you need to retain.

Administrators configure the shared policy directory in dashboard settings:

```toml
[policies]
save_path = "/shared/qa/policies"

[tabs]
regression_policies = true
```

The default directory is `qa_tool_policies` relative to the service working
directory. The service needs write access to save revisions. All dashboard
users share these policies under the existing trust model; there are no
per-user policy permissions. Use persistent, backed-up storage and mount this
directory into containers separately from the read-only artifact store.
Read-only deployments can still preview and download policies, but saving
requires a writable policy directory. Comparison evidence uses the separately
configured `[archive].save_path` and `[archive].search_paths`.

## Policy file

Policies use TOML and require schema version 1:

```toml
schema_version = 1

[gate]
unmatched_models = "fail"

[metrics.density]
direction = "increase"
absolute_tolerance = 0.02
percentage_tolerance = 1.0

[metrics.error]
direction = "either"
percentage_tolerance = 5.0
```

Each metric rule requires `direction` and at least one tolerance.

| Field | Meaning |
| --- | --- |
| `direction = "increase"` | Only a higher test mean is a regression. |
| `direction = "decrease"` | Only a lower test mean is a regression. |
| `direction = "either"` | A change in either direction is a regression. |
| `absolute_tolerance` | Allowed change in the metric's own units. |
| `percentage_tolerance` | Allowed change as a percentage of the absolute base mean. |

When both tolerances are present, the effective allowance is:

```text
max(absolute_tolerance, abs(base_mean) * percentage_tolerance / 100)
```

The exact boundary passes. For a zero base mean, percentage tolerance
contributes zero, so configure an absolute tolerance when movement away from
zero is acceptable. Tolerances must be finite and non-negative; unknown policy
fields are rejected.

By default, a model found on only one side becomes a failing JUnit case. Set
`unmatched_models = "ignore"` only when differing model coverage is expected.
The selected collections must still have at least one model in common.

## Commands

Gate two versions:

```bash
qa-tool check versions v1.0.0 v2.0.0 \
  --policy regression-policy.toml \
  --output regression.xml
```

Gate aggregate model groups:

```bash
qa-tool check models \
  --base h2 --base he \
  --test co2 --test ar \
  --policy regression-policy.toml \
  --output regression.xml
```

Gate collections selected by any run field:

```bash
qa-tool check collections \
  --field git_branch \
  --base main \
  --test candidate \
  --match exact \
  --policy regression-policy.toml \
  --output regression.xml
```

The collection command supports the same `exact`, `starts-with`, `contains`,
`regex`, and `non-empty` matching modes as `qa-tool compare collections`.

If `--output` is omitted, clean JUnit XML is written to standard output and
archive diagnostics are written to standard error. Output files are written
atomically and are not replaced unless `--force` is supplied. `--database`,
`--settings`, and `--archive-dir` use the same meanings as comparison commands.

## Exit codes

| Code | Meaning |
| --- | --- |
| `0` | The policy was evaluated and every case passed. |
| `1` | The policy was evaluated and at least one regression or coverage case failed. |
| `2` | The policy, command, database, selection, or output was invalid. |

Exit code 1 is an evaluated QA result, not a tool failure. Passing and failing
evaluations both create a snapshot before the command exits.

## JUnit report

The report contains one xUnit2 test case per model and metric. Failed policy
rules have a `<failure type="regression">` element. Test-case properties record
the base and test means, absolute and percentage changes, direction, configured
tolerances, effective allowed change, and evaluated regression change.

Unmatched models are represented by `model_coverage` failure cases. Invalid or
non-finite input does not produce a misleading JUnit result; it exits with code
2 instead.

## CI example

This GitHub Actions fragment retains the JUnit report and immutable comparison
snapshot even when the policy fails, then propagates the gate's exit code:

```yaml
- name: Run QA regression gate
  id: qa_gate
  shell: bash
  run: |
    set +e
    qa-tool check versions v1.0.0 v2.0.0 \
      --policy regression-policy.toml \
      --output qa-regression.xml \
      --archive-dir qa_tool_archive
    code=$?
    echo "code=$code" >> "$GITHUB_OUTPUT"
    exit 0

- name: Upload gate evidence
  if: always()
  uses: actions/upload-artifact@v4
  with:
    name: qa-regression-gate
    path: |
      qa-regression.xml
      qa_tool_archive/

- name: Enforce gate result
  if: always()
  shell: bash
  run: exit "${{ steps.qa_gate.outputs.code }}"
```

CI systems with native JUnit ingestion can publish `qa-regression.xml` as a
test report so each model and metric appears as an individual case.

## Preserved evidence

Gate snapshots add `gate-policy.toml` and `gate-results.xml` to the normal
comparison inputs, calculated data, standalone HTML report, manifest, and
checksums. The manifest records the aggregate status and failed cases, while
the HTML report shows the same gate summary. Use `qa-tool archive verify` to
verify the complete snapshot.


## Regression heatmaps

**Compare Versions** and **Compare Collection** offer a shared policy revision
selector above their regression heatmaps. **Regression Policies** previews the
currently edited policy as a heatmap. Rows are models; columns are policy
parameters. A cell's colour uses directional regression change divided by the
effective allowed change, so parameters with different units can be compared.
The exact 1x boundary passes; exceeding it fails. Colours saturate at 2x, while
hover details retain the exact means, allowed change, and regression change.
Zero tolerances are handled explicitly. Labels show PASS, FAIL, or Unknown;
missing models follow the policy's unmatched-model rule. Unavailable or
non-finite parameter means appear grey rather than as passes. A heatmap may
show evaluable cells even when missing data prevents a complete gate result.
Narrow the shared filters when the analytical row limit is exceeded.

## Model coverage and stability across versions

On **Models** or **Versions**, expand **Model coverage and stability**:

- **Coverage** shows model-by-version run counts or finite observation counts
  for a selected numeric parameter. Missing combinations show zero.
- **Policy stability** compares every displayed version to a fixed reference
  version using a selected saved policy. Each model/version cell shows the
  fraction of policy parameters passing, with rule counts in the cell.
- Set a minimum valid run count (default three) for every parameter on both
  sides. A cell stays grey if any parameter lacks sufficient evidence or
  cannot be evaluated. Reference cells are marked explicitly.

Choose up to 50 versions to display (the latest 20 by semantic version order
are selected initially), and download the underlying heatmap data as CSV.
Shared filters apply, and these views require the complete filtered selection.
The reference is fixed rather than rolling: a sequence of small degradations
cannot hide by being compared only with the immediately preceding release.

This is evidence of stability against the chosen policy and reference, not a
measure of overall model correctness or statistical confidence. The score is
an equally weighted fraction of configured rules, not a failure probability.
Review coverage and run distributions alongside it; changing the policy,
reference, filters, or minimum sample count changes the interpretation.
