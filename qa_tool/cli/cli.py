"""Rich Click command tree for QA Tool."""

from __future__ import annotations

import json
import sys
import tempfile
import tomllib
from collections.abc import Callable, Sequence
from functools import wraps
from importlib.resources import files
from pathlib import Path
from typing import Any, ParamSpec, TextIO, TypeVar, cast

import pandas as pd
import rich_click as click
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from qa_tool.cli import commands
from qa_tool.cli.rendering import OutputFormat, require_png_support
from qa_tool.core.archive import (
    ARCHIVE_FORMATS,
    DATA_FORMATS,
    ArchiveOptions,
    ComparisonArchive,
    comparison_archive_bytes,
    create_comparison_archive,
    find_comparison_archive_in_roots,
    list_comparison_archives_from_roots,
    local_artifact_paths,
    verify_comparison_archive,
)
from qa_tool.core.artifacts import ArtifactLimits
from qa_tool.core.comparisons import (
    build_collection_metric_deltas,
    build_model_comparison,
    build_run_scalar_comparison,
)
from qa_tool.core.doctor import DoctorReport, inspect_database
from qa_tool.core.gates import GateEvaluation, GatePolicy, evaluate_gate, gate_evaluation_junit, load_gate_policy
from qa_tool.core.queries import load_runs, metric_columns, select_collection
from qa_tool.core.settings import load_settings
from qa_tool.ingest.core import ingest_run
from qa_tool.ingest.settings import load_settings as load_ingest_settings
from qa_tool.webapp.launch import launch_webapp

DEFAULT_FORMATS = ("html", "csv", "parquet")
OUTPUT_FORMAT = click.Choice(["html", "png", "csv", "parquet"], case_sensitive=False)
MATCH_MODE = click.Choice(["exact", "starts-with", "contains", "regex", "non-empty"], case_sensitive=False)

click.rich_click.TEXT_MARKUP = None
click.rich_click.SHOW_ARGUMENTS = True
click.rich_click.GROUP_ARGUMENTS_OPTIONS = True

CommandCallback = TypeVar("CommandCallback", bound=Callable[..., Any])
CallbackParams = ParamSpec("CallbackParams")
CallbackResult = TypeVar("CallbackResult")


def handle_errors(
    function: Callable[CallbackParams, CallbackResult],
) -> Callable[CallbackParams, CallbackResult]:
    """Convert expected domain failures into concise Rich Click errors."""

    @wraps(function)
    def wrapped(*args: CallbackParams.args, **kwargs: CallbackParams.kwargs) -> CallbackResult:
        try:
            return function(*args, **kwargs)
        except (FileNotFoundError, ValueError) as error:
            raise click.ClickException(str(error)) from error

    return wrapped


def analysis_options(function: CommandCallback) -> CommandCallback:
    """Add options shared by commands that analyze the runs database."""
    decorators = (
        click.option("--database", type=click.Path(path_type=Path), help="Override the configured DuckDB path."),
        click.option(
            "--settings", type=click.Path(exists=True, dir_okay=False, path_type=Path), help="Analysis settings TOML."
        ),
        click.option(
            "--output-dir",
            type=click.Path(file_okay=False, path_type=Path),
            default=Path("qa_tool_output"),
            show_default=True,
            help="Directory for generated artifacts.",
        ),
        click.option(
            "--format",
            "formats",
            type=OUTPUT_FORMAT,
            multiple=True,
            default=DEFAULT_FORMATS,
            show_default=True,
            help="Output format; repeat to select several. PNG requires qa-tool[png].",
        ),
        click.option("--metric", help="Numeric metric to analyze; omit to use every numeric metric."),
    )
    callback: Callable[..., Any] = function
    for decorator in reversed(decorators):
        callback = decorator(callback)
    return cast(CommandCallback, callback)


def comparison_options(function: CommandCallback) -> CommandCallback:
    """Add options shared by commands that create comparison snapshots."""
    decorators = (
        click.option(
            "--archive-format",
            type=click.Choice(list(ARCHIVE_FORMATS)),
            help="Portable archive format (default: tar.gz or [archive] setting).",
        ),
        click.option(
            "--data-format",
            type=click.Choice(DATA_FORMATS),
            help="Snapshot table format (default: parquet or [archive] setting).",
        ),
        click.option("--database", type=click.Path(path_type=Path), help="Override the configured DuckDB path."),
        click.option(
            "--settings", type=click.Path(exists=True, dir_okay=False, path_type=Path), help="Analysis settings TOML."
        ),
        click.option(
            "--archive-dir",
            type=click.Path(file_okay=False, path_type=Path),
            help="Override the comparison archive directory from settings.",
        ),
        click.option("--metric", help="Numeric metric to compare; omit to use every numeric metric."),
    )
    callback: Callable[..., Any] = function
    for decorator in reversed(decorators):
        callback = decorator(callback)
    return cast(CommandCallback, callback)


class GateCommandError(click.ClickException):
    """Invalid gate configuration or input data."""

    exit_code = 2


def handle_gate_errors(
    function: Callable[CallbackParams, CallbackResult],
) -> Callable[CallbackParams, CallbackResult]:
    """Map gate input failures to the documented exit code 2."""

    @wraps(function)
    def wrapped(*args: CallbackParams.args, **kwargs: CallbackParams.kwargs) -> CallbackResult:
        try:
            return function(*args, **kwargs)
        except (FileNotFoundError, OSError, ValueError) as error:
            raise GateCommandError(str(error)) from error

    return wrapped


def gate_options(function: CommandCallback) -> CommandCallback:
    """Add policy, output, database, and archive options to gate commands."""
    decorators = (
        click.option(
            "--policy",
            type=click.Path(exists=True, dir_okay=False, path_type=Path),
            required=True,
            help="Versioned TOML regression policy.",
        ),
        click.option(
            "--output",
            type=click.Path(dir_okay=False, path_type=Path),
            help="Write JUnit XML atomically instead of printing it to stdout.",
        ),
        click.option("--force", is_flag=True, help="Replace an existing JUnit output file."),
        click.option("--database", type=click.Path(path_type=Path), help="Override the configured DuckDB path."),
        click.option(
            "--settings", type=click.Path(exists=True, dir_okay=False, path_type=Path), help="Analysis settings TOML."
        ),
        click.option(
            "--archive-dir",
            type=click.Path(file_okay=False, path_type=Path),
            help="Override the comparison archive directory from settings.",
        ),
    )
    callback: Callable[..., Any] = function
    for decorator in reversed(decorators):
        callback = decorator(callback)
    return cast(CommandCallback, callback)


def print_saved_archive(archive: ComparisonArchive) -> None:
    """Print the identity and location of a newly saved archive."""
    Console().print(f"[bold green]Saved comparison {archive.snapshot_id}[/bold green]\n{archive.path}")


def comparison_archive_formats(
    settings: dict[str, Any], archive_format: str | None, data_format: str | None
) -> dict[str, str]:
    """Resolve per-command overrides and validated TOML format defaults."""
    values = dict(settings.get("archive", {}))
    if archive_format is not None:
        values["archive_format"] = archive_format
    if data_format is not None:
        values["data_format"] = data_format
    options = ArchiveOptions.from_mapping(values)
    return {"archive_format": options.archive_format, "data_format": options.data_format}


def comparison_archive_root(archive_dir: Path | None, settings: dict[str, Any]) -> Path:
    """Resolve a CLI override or the archive path from analysis settings."""
    return archive_dir or Path(settings.get("archive", {}).get("save_path", "qa_tool_archive"))


def load_command_settings(settings_path: Path | None) -> dict[str, Any]:
    """Load packaged analysis settings with an optional TOML override."""
    settings_text = files("qa_tool.webapp").joinpath("default_settings.toml").read_text(encoding="utf-8")
    return load_settings(tomllib.loads(settings_text), settings_path)


def load_command_runs(
    database: Path | None,
    settings_path: Path | None,
) -> tuple[pd.DataFrame, list[str], int, dict[str, Any]]:
    """Load configured, normalized runs and the plot height."""
    settings = load_command_settings(settings_path)
    database_settings = settings["database"]
    database_path = database or Path(database_settings["path"])
    columns = database_settings.get("columns", {})
    runs = load_runs(database_path, columns.get("model", "model"), columns.get("version", "version"))
    return runs, metric_columns(runs), int(settings["plots"]["height"]), settings


def load_command_gate_policy(policy_path: Path, available_metrics: list[str]) -> tuple[GatePolicy, str]:
    """Load a gate policy and verify that its metrics exist in the database."""
    policy, source = load_gate_policy(policy_path)
    missing = sorted(set(policy.metric_names) - set(available_metrics))
    if missing:
        raise ValueError("Policy metric(s) are unavailable in the database: " + ", ".join(missing))
    return policy, source


def _write_gate_output(output: Path, contents: str, *, force: bool) -> None:
    """Atomically write JUnit XML, refusing replacement unless requested."""
    if output.exists() and not force:
        raise ValueError(f"Output already exists: {output}. Use --force to replace it.")
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=output.parent,
            prefix=f".{output.name}.",
            delete=False,
        ) as temporary:
            temporary.write(contents)
            temporary_path = Path(temporary.name)
        temporary_path.replace(output)
    except Exception:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
        raise


def _gate_summary(evaluation: GateEvaluation) -> dict[str, Any]:
    """Return the compact gate evidence stored in an archive manifest."""
    return {
        "status": evaluation.status,
        "evaluated": len(evaluation.results),
        "passed": evaluation.passed,
        "failed": evaluation.failed,
        "failures": [
            f"{result.model}/{result.metric}: {result.reason}"
            for result in evaluation.results
            if result.status == "failed"
        ],
    }


def complete_gate(
    *,
    policy: GatePolicy,
    policy_text: str,
    comparison_type: str,
    base_label: str,
    test_label: str,
    base_runs: pd.DataFrame,
    test_runs: pd.DataFrame,
    comparison: pd.DataFrame,
    base_models: set[str],
    test_models: set[str],
    parameters: dict[str, Any],
    archive_root: Path,
    output: Path | None,
    force: bool,
) -> None:
    """Evaluate, archive, emit JUnit, and exit non-zero for a regression."""
    if output is not None and output.exists() and not force:
        raise ValueError(f"Output already exists: {output}. Use --force to replace it.")
    evaluation = evaluate_gate(comparison, policy, base_models=base_models, test_models=test_models)
    junit = gate_evaluation_junit(evaluation)
    archive = create_comparison_archive(
        archive_root,
        comparison_type=comparison_type,
        base_label=base_label,
        test_label=test_label,
        base_runs=base_runs,
        test_runs=test_runs,
        comparison=comparison,
        metrics=policy.metric_names,
        parameters=parameters,
        gate_policy_text=policy_text,
        gate_results_xml=junit,
        gate_summary=_gate_summary(evaluation),
    )
    if output is None:
        click.echo(junit, nl=False)
    else:
        _write_gate_output(output, junit, force=force)
        click.echo(f"Wrote JUnit report to {output}", err=True)
    click.echo(f"Saved gate snapshot {archive.snapshot_id} at {archive.path}", err=True)
    if evaluation.status == "failed":
        raise click.exceptions.Exit(1)


def version_comparison_data(
    runs: pd.DataFrame,
    base_version: str,
    test_version: str,
    metrics: list[str],
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Select version collections and build their shared-model deltas."""
    base_runs = runs[runs["version"] == base_version]
    test_runs = runs[runs["version"] == test_version]
    if base_runs.empty or test_runs.empty:
        raise ValueError("Both version selections must match at least one run")
    comparison = build_collection_metric_deltas(base_runs, base_version, test_runs, test_version, metrics)
    if comparison.empty:
        raise ValueError("No models are present in both selected versions")
    return base_runs, test_runs, comparison


def model_comparison_data(
    runs: pd.DataFrame,
    base_models: tuple[str, ...],
    test_models: tuple[str, ...],
    metrics: list[str],
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Select model groups and build their aggregate deltas."""
    base_runs = runs[runs["model"].isin(base_models)]
    test_runs = runs[runs["model"].isin(test_models)]
    if base_runs.empty or test_runs.empty:
        raise ValueError("Both model selections must match at least one run")
    comparison = build_model_comparison(runs, list(base_models), list(test_models), metrics)
    return base_runs, test_runs, comparison


def collection_comparison_data(
    runs: pd.DataFrame,
    field: str,
    base_values: tuple[str, ...],
    test_values: tuple[str, ...],
    match_mode: str,
    metrics: list[str],
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Select arbitrary collections and build their shared-model deltas."""
    base_runs = select_collection(runs, field, list(base_values), match_mode)
    test_runs = select_collection(runs, field, list(test_values), match_mode)
    if base_runs.empty or test_runs.empty:
        raise ValueError("Both collection selections must match at least one run")
    comparison = build_collection_metric_deltas(
        base_runs,
        ", ".join(base_values),
        test_runs,
        ", ".join(test_values),
        metrics,
    )
    if comparison.empty:
        raise ValueError("No models are present in both selected collections")
    return base_runs, test_runs, comparison


def prepare_analysis(
    database: Path | None,
    settings: Path | None,
    metric: str | None,
    formats: tuple[str, ...],
    *,
    require_outputs: bool = True,
) -> tuple[pd.DataFrame, list[str], int, list[OutputFormat]]:
    """Validate output support and load data shared by analysis commands."""
    selected_formats = cast(list[OutputFormat], list(formats))
    if require_outputs:
        require_png_support(selected_formats)
    runs, available_metrics, plot_height, _ = load_command_runs(database, settings)
    metrics = commands.selected_metrics(metric, available_metrics)
    return runs, metrics, plot_height, selected_formats


def artifact_stream(context: click.Context) -> TextIO | None:
    """Return stderr for verbose artifact reporting, otherwise no stream."""
    return sys.stderr if context.find_root().params.get("verbose", False) else None


@click.group(context_settings={"help_option_names": ["-h", "--help"]})
@click.option("-v", "--verbose", is_flag=True, help="Print every generated file path.")
@click.version_option(package_name="qa-tool")
def cli(*, verbose: bool) -> None:
    """Ingest, report on, compare, and serve QA run data."""


def _print_doctor_report(report: DoctorReport) -> None:
    """Render one database inspection for a terminal user."""
    console = Console()
    details = Table.grid(padding=(0, 2))
    details.add_column(style="bold cyan", justify="right")
    details.add_column()
    details.add_row("Database", report.database)
    details.add_row("Runs table", report.runs_table)
    details.add_row("Summary table", report.summary_table)
    details.add_row("Run count", "unknown" if report.run_count is None else str(report.run_count))
    if report.passed:
        console.print(Panel(details, title="[bold green]✓ Database healthy", border_style="green"))
        return

    console.print(Panel(details, title="[bold red]✗ Database issues found", border_style="red"))
    findings = Table(show_header=True, header_style="bold")
    findings.add_column("Code", style="red")
    findings.add_column("Finding")
    for finding in report.findings:
        findings.add_row(finding.code, finding.message)
    console.print(findings)


@cli.command()
@click.option("--database", type=click.Path(path_type=Path), help="Override the configured DuckDB path.")
@click.option(
    "--settings",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="Dashboard/analysis settings TOML.",
)
@click.option(
    "--ingest-settings",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="Ingestion settings TOML defining the database contract.",
)
@click.option(
    "--format",
    "output_format",
    type=click.Choice(["text", "json"], case_sensitive=False),
    default="text",
    show_default=True,
    help="Human-readable text or machine-readable JSON.",
)
@handle_errors
def doctor(
    database: Path | None,
    settings: Path | None,
    ingest_settings: Path | None,
    output_format: str,
) -> None:
    """Inspect a QA Tool database without modifying it."""
    dashboard_settings = load_command_settings(settings)
    ingestion_settings = load_ingest_settings(ingest_settings)
    database_path = database or Path(dashboard_settings["database"]["path"])
    report = inspect_database(database_path, dashboard_settings, ingestion_settings)
    if output_format == "json":
        click.echo(json.dumps(report.to_dict(), indent=2, sort_keys=True))
    else:
        _print_doctor_report(report)
    if not report.passed:
        raise click.exceptions.Exit(1)


@cli.command()
@click.argument("artifact_path", type=click.Path(exists=True, path_type=Path))
@click.option(
    "--metadata",
    type=click.Path(path_type=Path),
    help="Metadata JSON file path, or archive member path (a local file takes precedence).",
)
@click.option("--settings", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--database", type=click.Path(path_type=Path), help="Override the ingestion database path.")
@click.option(
    "--force",
    is_flag=True,
    help="Replace a same-UID row only when the stored run is incomplete.",
)
@click.option(
    "--clobber",
    is_flag=True,
    help="Delete all same-UID rows and replace them, even when complete.",
)
@handle_errors
def ingest(
    artifact_path: Path,
    metadata: Path | None,
    settings: Path | None,
    database: Path | None,
    force: bool,
    clobber: bool,
) -> None:
    """Append metadata from an artifact directory or tar archive to DuckDB.

    For compute/user/platform Trends, include optional metadata keys:
    wallclock (elapsed seconds), procs (total positive integer process count),
    user (run submitter), platform (execution environment), and memory_hwm
    (a consistent memory unit). Compute usage requires BOTH procs and wallclock;
    allocated process-hours = procs * wallclock / 3600. Missing values are not zero.

    Model failure trends also need status (for example passed or failed), model,
    and date. Set the status field and recognised outcomes in dashboard [trends].

    Keep date as the run timestamp for What's New and Trends. These fields are
    optional for ingestion. Preserve them in include/exclude settings; declare
    procs as BIGINT, wallclock/memory_hwm as DOUBLE, and user/platform as VARCHAR.
    Existing column names and wallclock units can be mapped in dashboard [trends].
    """
    ingestion_settings = load_ingest_settings(settings)
    if database is not None:
        ingestion_settings["database"]["path"] = str(database)
    result = ingest_run(artifact_path, metadata, ingestion_settings, force=force, clobber=clobber)

    details = Table.grid(padding=(0, 2))
    details.add_column(style="bold cyan", justify="right")
    details.add_column()
    details.add_row("Artifact", str(artifact_path))
    details.add_row("Database", str(result["database"]))
    details.add_row("Runs table", str(result["runs_table"]))
    details.add_row("Summary table", str(result["summary_table"]))
    details.add_row("Stored columns", ", ".join(result["columns"]))
    if result["replaced"]:
        action = "Clobbered" if clobber else "Recovered"
        details.add_row(action, f"Replaced {result['replaced_rows']} row(s) with the same UID")
    console = Console()
    console.print(Panel(details, title="[bold green]✓ Ingested run", border_style="green"))
    inferred_types = result["inferred_types"]
    if inferred_types:
        suggestions = "\n".join(f'{column} = "{type_name}"' for column, type_name in inferred_types.items())
        console.print(
            Panel(
                "New column types were inferred from their first non-null values. "
                "Add these entries to `[input.types]` for an authoritative schema:\n\n"
                f"{suggestions}",
                title="[bold yellow]⚠ Inferred column types",
                border_style="yellow",
            )
        )


@cli.command("serve", context_settings={"ignore_unknown_options": True})
@click.option("--settings", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option(
    "--allow-unsafe-pickle",
    is_flag=True,
    help="Render trusted pickle artifacts. Use only for a local dashboard.",
)
@click.argument("streamlit_args", nargs=-1, type=click.UNPROCESSED)
def serve(settings: Path | None, allow_unsafe_pickle: bool, streamlit_args: tuple[str, ...]) -> None:
    """Launch the Streamlit dashboard."""
    arguments = list(streamlit_args)
    if allow_unsafe_pickle:
        address = next(
            (argument.partition("=")[2] for argument in arguments if argument.startswith("--server.address=")),
            None,
        )
        if "--server.address" in arguments:
            address_index = arguments.index("--server.address")
            address = arguments[address_index + 1] if address_index + 1 < len(arguments) else ""
        if address not in {None, "127.0.0.1", "localhost", "::1"}:
            raise click.ClickException("Unsafe pickle rendering is restricted to a loopback server address.")
        if address is None:
            arguments.append("--server.address=127.0.0.1")

    app_arguments: list[str] = []
    if settings is not None:
        app_arguments.extend(["--settings", str(settings)])
    if allow_unsafe_pickle:
        app_arguments.append("--allow-unsafe-pickle")
    if app_arguments:
        arguments.extend(["--", *app_arguments])
    exit_code = launch_webapp(arguments)
    if exit_code:
        raise click.ClickException(f"Streamlit exited with status {exit_code}.")


@cli.group()
def report() -> None:
    """Generate exploratory reports and plots."""


@report.command("models")
@click.argument("models", nargs=-1, required=True)
@analysis_options
@click.pass_context
@handle_errors
def report_models(
    context: click.Context,
    models: tuple[str, ...],
    database: Path | None,
    settings: Path | None,
    output_dir: Path,
    formats: tuple[str, ...],
    metric: str | None,
) -> None:
    """Report metrics by version for one or more models."""
    runs, metrics, plot_height, selected_formats = prepare_analysis(database, settings, metric, formats)
    console = Console()
    for selected_metric in metrics:
        commands.show_models(
            console,
            runs,
            list(models),
            selected_metric,
            output_dir,
            selected_formats,
            plot_height,
            artifact_stream(context),
        )


@report.command("versions")
@click.argument("versions", nargs=-1, required=True)
@click.option("--cdf-version", help="Selected version to use for the empirical CDF.")
@analysis_options
@click.pass_context
@handle_errors
def report_versions(
    context: click.Context,
    versions: tuple[str, ...],
    cdf_version: str | None,
    database: Path | None,
    settings: Path | None,
    output_dir: Path,
    formats: tuple[str, ...],
    metric: str | None,
) -> None:
    """Report metrics by model for one or more versions."""
    runs, metrics, plot_height, selected_formats = prepare_analysis(database, settings, metric, formats)
    console = Console()
    for selected_metric in metrics:
        commands.show_versions(
            console,
            runs,
            list(versions),
            selected_metric,
            cdf_version,
            output_dir,
            selected_formats,
            plot_height,
            artifact_stream(context),
        )


@cli.group()
def compare() -> None:
    """Compare runs, versions, models, or arbitrary collections."""


@compare.command("versions")
@click.argument("base_version")
@click.argument("test_version")
@comparison_options
@handle_errors
def compare_versions(
    base_version: str,
    test_version: str,
    database: Path | None,
    settings: Path | None,
    archive_dir: Path | None,
    archive_format: str | None,
    data_format: str | None,
    metric: str | None,
) -> None:
    """Compare two versions across their shared models."""
    runs, available_metrics, _, analysis_settings = load_command_runs(database, settings)
    metrics = commands.selected_metrics(metric, available_metrics)
    base_runs, test_runs, comparison = version_comparison_data(runs, base_version, test_version, metrics)
    commands.print_dataframe(Console(), comparison, f"{test_version} minus {base_version}")
    print_saved_archive(
        create_comparison_archive(
            comparison_archive_root(archive_dir, analysis_settings),
            **comparison_archive_formats(analysis_settings, archive_format, data_format),
            comparison_type="versions",
            base_label=base_version,
            test_label=test_version,
            base_runs=base_runs,
            test_runs=test_runs,
            comparison=comparison,
            metrics=metrics,
        )
    )


@compare.command("models")
@click.option("--base", "base_models", multiple=True, required=True, help="Base model; repeat for several.")
@click.option("--test", "test_models", multiple=True, required=True, help="Test model; repeat for several.")
@comparison_options
@handle_errors
def compare_models(
    base_models: tuple[str, ...],
    test_models: tuple[str, ...],
    database: Path | None,
    settings: Path | None,
    archive_dir: Path | None,
    archive_format: str | None,
    data_format: str | None,
    metric: str | None,
) -> None:
    """Compare aggregate values for two model groups."""
    runs, available_metrics, _, analysis_settings = load_command_runs(database, settings)
    metrics = commands.selected_metrics(metric, available_metrics)
    base_runs, test_runs, comparison = model_comparison_data(runs, base_models, test_models, metrics)
    commands.print_dataframe(Console(), comparison, f"Models {', '.join(test_models)} minus {', '.join(base_models)}")
    print_saved_archive(
        create_comparison_archive(
            comparison_archive_root(archive_dir, analysis_settings),
            **comparison_archive_formats(analysis_settings, archive_format, data_format),
            comparison_type="models",
            base_label=", ".join(base_models),
            test_label=", ".join(test_models),
            base_runs=base_runs,
            test_runs=test_runs,
            comparison=comparison,
            metrics=metrics,
            parameters={"base_models": list(base_models), "test_models": list(test_models)},
        )
    )


@compare.command("collections")
@click.option("--field", required=True, help="Database column used to select each collection.")
@click.option("--base", "base_values", multiple=True, required=True, help="Base value; repeat for several.")
@click.option("--test", "test_values", multiple=True, required=True, help="Test value; repeat for several.")
@click.option("--match", "match_mode", type=MATCH_MODE, default="exact", show_default=True)
@click.option("--terse", is_flag=True, help="Print one compact delta table without saving a snapshot.")
@comparison_options
@handle_errors
def compare_collections(
    field: str,
    base_values: tuple[str, ...],
    test_values: tuple[str, ...],
    match_mode: str,
    terse: bool,
    database: Path | None,
    settings: Path | None,
    archive_dir: Path | None,
    archive_format: str | None,
    data_format: str | None,
    metric: str | None,
) -> None:
    """Compare two collections selected from any database field."""
    runs, available_metrics, _, analysis_settings = load_command_runs(database, settings)
    metrics = commands.selected_metrics(metric, available_metrics)
    console = Console()
    if terse:
        commands.show_terse_collection_comparison(
            console, runs, field, list(base_values), list(test_values), match_mode, metrics
        )
        return
    base_label = ", ".join(base_values)
    test_label = ", ".join(test_values)
    base_runs, test_runs, comparison = collection_comparison_data(
        runs, field, base_values, test_values, match_mode, metrics
    )
    commands.print_dataframe(console, comparison, f"{test_label} minus {base_label}")
    print_saved_archive(
        create_comparison_archive(
            comparison_archive_root(archive_dir, analysis_settings),
            **comparison_archive_formats(analysis_settings, archive_format, data_format),
            comparison_type="collections",
            base_label=base_label,
            test_label=test_label,
            base_runs=base_runs,
            test_runs=test_runs,
            comparison=comparison,
            metrics=metrics,
            parameters={
                "field": field,
                "match": match_mode,
                "base_values": list(base_values),
                "test_values": list(test_values),
            },
        )
    )


@compare.command("runs")
@click.argument("top_uid")
@click.argument("bottom_uid")
@comparison_options
@handle_errors
def compare_runs(
    top_uid: str,
    bottom_uid: str,
    database: Path | None,
    settings: Path | None,
    archive_dir: Path | None,
    archive_format: str | None,
    data_format: str | None,
    metric: str | None,
) -> None:
    """Compare scalar metrics for two runs selected by UID."""
    runs, available_metrics, _, analysis_settings = load_command_runs(database, settings)
    metrics = commands.selected_metrics(metric, available_metrics)
    top_matches = runs[runs["uid"].astype(str) == top_uid]
    bottom_matches = runs[runs["uid"].astype(str) == bottom_uid]
    if len(top_matches) != 1:
        raise ValueError(f"Top UID {top_uid!r} must match exactly one run; found {len(top_matches)}.")
    if len(bottom_matches) != 1:
        raise ValueError(f"Bottom UID {bottom_uid!r} must match exactly one run; found {len(bottom_matches)}.")
    if top_uid == bottom_uid:
        raise ValueError("Choose two different run UIDs.")

    top_run = top_matches.iloc[0]
    bottom_run = bottom_matches.iloc[0]
    comparison = build_run_scalar_comparison(top_run, bottom_run, metrics)
    commands.print_dataframe(Console(), comparison, f"Run {bottom_uid} minus {top_uid}")
    print_saved_archive(
        create_comparison_archive(
            comparison_archive_root(archive_dir, analysis_settings),
            **comparison_archive_formats(analysis_settings, archive_format, data_format),
            comparison_type="runs",
            base_label=top_uid,
            test_label=bottom_uid,
            base_runs=top_matches,
            test_runs=bottom_matches,
            comparison=comparison,
            metrics=metrics,
            parameters={"orientation": "bottom_minus_top"},
            artifact_paths=local_artifact_paths(
                pd.concat([top_matches, bottom_matches], ignore_index=True),
                analysis_settings["database"].get("artifact_root", ""),
            ),
            artifact_limits=ArtifactLimits.from_mapping(analysis_settings.get("artifacts")),
        )
    )


@cli.group()
def check() -> None:
    """Evaluate collection comparisons against a regression policy."""


@check.command("versions")
@click.argument("base_version")
@click.argument("test_version")
@gate_options
@handle_gate_errors
def check_versions(
    base_version: str,
    test_version: str,
    policy: Path,
    output: Path | None,
    force: bool,
    database: Path | None,
    settings: Path | None,
    archive_dir: Path | None,
) -> None:
    """Gate a test version against a base version."""
    runs, available_metrics, _, analysis_settings = load_command_runs(database, settings)
    gate_policy, policy_text = load_command_gate_policy(policy, available_metrics)
    base_runs, test_runs, comparison = version_comparison_data(
        runs, base_version, test_version, gate_policy.metric_names
    )
    complete_gate(
        policy=gate_policy,
        policy_text=policy_text,
        comparison_type="versions",
        base_label=base_version,
        test_label=test_version,
        base_runs=base_runs,
        test_runs=test_runs,
        comparison=comparison,
        base_models=set(base_runs["model"].dropna().astype(str)),
        test_models=set(test_runs["model"].dropna().astype(str)),
        parameters={"gate": True},
        archive_root=comparison_archive_root(archive_dir, analysis_settings),
        output=output,
        force=force,
    )


@check.command("models")
@click.option("--base", "base_models", multiple=True, required=True, help="Base model; repeat for several.")
@click.option("--test", "test_models", multiple=True, required=True, help="Test model; repeat for several.")
@gate_options
@handle_gate_errors
def check_models(
    base_models: tuple[str, ...],
    test_models: tuple[str, ...],
    policy: Path,
    output: Path | None,
    force: bool,
    database: Path | None,
    settings: Path | None,
    archive_dir: Path | None,
) -> None:
    """Gate aggregate test-model metrics against base models."""
    runs, available_metrics, _, analysis_settings = load_command_runs(database, settings)
    gate_policy, policy_text = load_command_gate_policy(policy, available_metrics)
    base_runs, test_runs, comparison = model_comparison_data(runs, base_models, test_models, gate_policy.metric_names)
    comparison.insert(0, "model", "aggregate")
    complete_gate(
        policy=gate_policy,
        policy_text=policy_text,
        comparison_type="models",
        base_label=", ".join(base_models),
        test_label=", ".join(test_models),
        base_runs=base_runs,
        test_runs=test_runs,
        comparison=comparison,
        base_models={"aggregate"},
        test_models={"aggregate"},
        parameters={"gate": True, "base_models": list(base_models), "test_models": list(test_models)},
        archive_root=comparison_archive_root(archive_dir, analysis_settings),
        output=output,
        force=force,
    )


@check.command("collections")
@click.option("--field", required=True, help="Database column used to select each collection.")
@click.option("--base", "base_values", multiple=True, required=True, help="Base value; repeat for several.")
@click.option("--test", "test_values", multiple=True, required=True, help="Test value; repeat for several.")
@click.option("--match", "match_mode", type=MATCH_MODE, default="exact", show_default=True)
@gate_options
@handle_gate_errors
def check_collections(
    field: str,
    base_values: tuple[str, ...],
    test_values: tuple[str, ...],
    match_mode: str,
    policy: Path,
    output: Path | None,
    force: bool,
    database: Path | None,
    settings: Path | None,
    archive_dir: Path | None,
) -> None:
    """Gate two arbitrary metadata-selected collections."""
    runs, available_metrics, _, analysis_settings = load_command_runs(database, settings)
    gate_policy, policy_text = load_command_gate_policy(policy, available_metrics)
    base_label = ", ".join(base_values)
    test_label = ", ".join(test_values)
    base_runs, test_runs, comparison = collection_comparison_data(
        runs, field, base_values, test_values, match_mode, gate_policy.metric_names
    )
    complete_gate(
        policy=gate_policy,
        policy_text=policy_text,
        comparison_type="collections",
        base_label=base_label,
        test_label=test_label,
        base_runs=base_runs,
        test_runs=test_runs,
        comparison=comparison,
        base_models=set(base_runs["model"].dropna().astype(str)),
        test_models=set(test_runs["model"].dropna().astype(str)),
        parameters={
            "gate": True,
            "field": field,
            "match": match_mode,
            "base_values": list(base_values),
            "test_values": list(test_values),
        },
        archive_root=comparison_archive_root(archive_dir, analysis_settings),
        output=output,
        force=force,
    )


@cli.group("archive")
def archive_group() -> None:
    """Inspect and recover saved comparison snapshots."""


def archive_search_options(function: CommandCallback) -> CommandCallback:
    """Add archive search settings to inspection commands."""
    decorators = (
        click.option(
            "--archive-dir",
            type=click.Path(file_okay=False, path_type=Path),
            multiple=True,
            help="Archive search directory; repeat to search several and override settings.",
        ),
        click.option(
            "--settings",
            type=click.Path(exists=True, dir_okay=False, path_type=Path),
            help="Analysis settings TOML containing archive.search_paths.",
        ),
    )
    callback: Callable[..., Any] = function
    for decorator in reversed(decorators):
        callback = decorator(callback)
    return cast(CommandCallback, callback)


def archive_search_roots(archive_dirs: tuple[Path, ...], settings_path: Path | None) -> list[Path]:
    """Resolve explicit archive directories or configured search paths."""
    if archive_dirs:
        return list(archive_dirs)
    settings = load_command_settings(settings_path)
    return [Path(path) for path in settings.get("archive", {}).get("search_paths", ["qa_tool_archive"])]


@archive_group.command("list")
@archive_search_options
def list_archives(archive_dir: tuple[Path, ...], settings: Path | None) -> None:
    """List saved comparison snapshots."""
    table = Table("ID", "Created", "User", "Type", "Base", "Test")
    for item in list_comparison_archives_from_roots(archive_search_roots(archive_dir, settings)):
        manifest = item.manifest
        table.add_row(
            item.snapshot_id,
            str(manifest.get("created_at", "")),
            str(manifest.get("created_by", "unknown")),
            str(manifest.get("comparison_type", "")),
            str(manifest.get("base_label", "")),
            str(manifest.get("test_label", "")),
        )
    Console().print(table)


@archive_group.command("show")
@click.argument("snapshot_id")
@archive_search_options
@handle_errors
def show_archive(snapshot_id: str, archive_dir: tuple[Path, ...], settings: Path | None) -> None:
    """Show the manifest for one comparison snapshot."""
    item = find_comparison_archive_in_roots(archive_search_roots(archive_dir, settings), snapshot_id)
    Console().print_json(data=item.manifest)
    Console().print(f"[dim]{item.path}[/dim]")


@archive_group.command("verify")
@click.argument("snapshot_id")
@archive_search_options
@handle_errors
def verify_archive(snapshot_id: str, archive_dir: tuple[Path, ...], settings: Path | None) -> None:
    """Verify every recorded file checksum in a comparison snapshot."""
    item = find_comparison_archive_in_roots(archive_search_roots(archive_dir, settings), snapshot_id)
    failures = verify_comparison_archive(item)
    if failures:
        raise ValueError("Archive verification failed: " + "; ".join(failures))
    Console().print(f"[bold green]Verified comparison {item.snapshot_id}[/bold green]")


@archive_group.command("export")
@click.argument("snapshot_id")
@click.option("--output", type=click.Path(dir_okay=False, path_type=Path), required=True)
@click.option(
    "--format",
    "export_format",
    type=click.Choice(["html", "tar.gz", "zip"]),
    help="Export format; inferred from .html, .zip, or .tar.gz output (otherwise tar.gz).",
)
@click.option("--force", is_flag=True, help="Replace an existing output file.")
@archive_search_options
@handle_errors
def export_archive(
    snapshot_id: str,
    output: Path,
    export_format: str | None,
    force: bool,
    archive_dir: tuple[Path, ...],
    settings: Path | None,
) -> None:
    """Export a complete snapshot archive or its standalone HTML report."""
    item = find_comparison_archive_in_roots(archive_search_roots(archive_dir, settings), snapshot_id)
    if output.exists() and not force:
        raise ValueError(f"Output already exists: {output}. Use --force to replace it.")
    output.parent.mkdir(parents=True, exist_ok=True)
    export_format = export_format or (
        "html" if output.suffix == ".html" else "zip" if output.suffix == ".zip" else "tar.gz"
    )
    data = (
        (item.path / "report.html").read_bytes()
        if export_format == "html"
        else comparison_archive_bytes(item, export_format)
    )
    output.write_bytes(data)
    Console().print(f"Exported {item.snapshot_id} to {output}")


@report.command("breakdown")
@click.option(
    "--by",
    "slice_by",
    type=click.Choice(["model", "version"]),
    default="model",
    show_default=True,
    help="Field used to group the breakdown.",
)
@analysis_options
@click.pass_context
@handle_errors
def report_breakdown(
    context: click.Context,
    slice_by: str,
    database: Path | None,
    settings: Path | None,
    output_dir: Path,
    formats: tuple[str, ...],
    metric: str | None,
) -> None:
    """Create run-count or metric-total breakdown charts."""
    runs, metrics, plot_height, selected_formats = prepare_analysis(database, settings, metric, formats)
    breakdown_metrics: list[str | None] = [None, *metrics] if metric is None else metrics
    console = Console()
    for selected_metric in breakdown_metrics:
        commands.show_breakdown(
            console,
            runs,
            slice_by,
            selected_metric,
            output_dir,
            selected_formats,
            plot_height,
            artifact_stream(context),
        )


def main(argv: Sequence[str] | None = None) -> None:
    """Run the command tree with optional explicit arguments for tests and modules."""
    try:
        exit_code = cli.main(args=list(argv) if argv is not None else None, prog_name="qa-tool", standalone_mode=False)
        if isinstance(exit_code, int) and exit_code:
            raise SystemExit(exit_code)
    except click.ClickException as error:
        error.show()
        raise SystemExit(error.exit_code) from error
    except click.exceptions.Exit as error:
        if error.exit_code:
            raise SystemExit(error.exit_code) from error
