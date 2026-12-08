"""Integration tests for the Rich QA Tool command-line interface."""

from __future__ import annotations

import json
from io import BytesIO
from pathlib import Path

import duckdb
import pytest
from junitparser import JUnitXml

from qa_tool.cli.cli import main


@pytest.fixture
def database_path(tmp_path: Path) -> Path:
    """Create a small DuckDB database containing two models and two versions."""
    path = tmp_path / "runs.duckdb"
    with duckdb.connect(str(path)) as connection:
        connection.execute(
            """
            CREATE TABLE runs (
                uid VARCHAR,
                name VARCHAR,
                model VARCHAR,
                version VARCHAR,
                date TIMESTAMP,
                density DOUBLE,
                error DOUBLE,
                git_branch VARCHAR,
                modified BOOLEAN
            )
            """
        )
        connection.executemany(
            "INSERT INTO runs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                ("a", "a", "h2", "v1.0.0", "2026-01-01", 1.0, 0.1, "main", False),
                ("b", "b", "co2", "v1.0.0", "2026-01-01", 2.0, 0.2, "main", False),
                ("c", "c", "h2", "v2.0.0", "2026-02-01", 1.5, 0.3, "release", True),
                ("d", "d", "co2", "v2.0.0", "2026-02-01", 2.5, 0.4, "release", True),
            ],
        )
    return path


def run_cli(database_path: Path, output_dir: Path, arguments: list[str]) -> None:
    """Invoke one CLI command with the fixture database and deterministic plot directory."""
    main(
        [
            *arguments,
            "--database",
            str(database_path),
            "--output-dir",
            str(output_dir),
            "--metric",
            "density",
            "--format",
            "html",
            "--format",
            "csv",
            "--format",
            "parquet",
        ]
    )


def write_gate_policy(tmp_path: Path, tolerance: float = 1.0) -> Path:
    """Write a one-metric policy for CLI gate tests."""
    path = tmp_path / "gate.toml"
    path.write_text(
        "\n".join(
            [
                "schema_version = 1",
                "[gate]",
                'unmatched_models = "fail"',
                "[metrics.density]",
                'direction = "increase"',
                f"absolute_tolerance = {tolerance}",
                "",
            ]
        ),
        encoding="utf-8",
    )
    return path


def test_root_help_lists_unified_commands(capsys: pytest.CaptureFixture[str]) -> None:
    """The generic entry point advertises ingestion, serving, and analysis commands."""
    main(["--help"])

    output = capsys.readouterr().out
    for command in ("ingest", "doctor", "serve", "report", "compare", "check", "archive"):
        assert command in output


def test_doctor_reports_healthy_database_as_text_and_json(
    database_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Doctor renders a healthy database for people and automation."""
    with duckdb.connect(str(database_path)) as connection:
        connection.execute(
            "CREATE TABLE run_summary AS "
            "SELECT CURRENT_TIMESTAMP AS refreshed_at, COUNT(*) AS run_count, "
            "COUNT(DISTINCT model) AS model_count, COUNT(DISTINCT version) AS version_count FROM runs"
        )

    main(["doctor", "--database", str(database_path)])
    assert "Database healthy" in capsys.readouterr().out

    main(["doctor", "--database", str(database_path), "--format", "json"])
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "passed"
    assert report["run_count"] == 4
    assert report["findings"] == []


def test_doctor_json_failure_is_structured_and_exits_one(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Contract violations remain machine-readable before the command exits one."""
    database = tmp_path / "runs.duckdb"
    with duckdb.connect(str(database)) as connection:
        connection.execute("CREATE TABLE runs (uid VARCHAR)")

    with pytest.raises(SystemExit, match="1"):
        main(["doctor", "--database", str(database), "--format", "json"])

    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "failed"
    assert report["finding_count"] > 0
    assert "missing_required_column" in {finding["code"] for finding in report["findings"]}


@pytest.mark.parametrize("removed_command", ["webapp", "model", "version", "pie"])
def test_removed_top_level_commands_have_no_legacy_alias(removed_command: str) -> None:
    """The reorganized CLI exposes only the new command vocabulary."""
    with pytest.raises(SystemExit, match="2"):
        main([removed_command, "--help"])


def test_serve_forwards_settings_and_streamlit_arguments(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The serve command separates Streamlit and application arguments."""
    settings_path = tmp_path / "settings.toml"
    settings_path.write_text("[page]\ntitle = 'Test'\n", encoding="utf-8")
    captured_arguments: list[str] = []

    def fake_launch(arguments: list[str]) -> int:
        captured_arguments.extend(arguments)
        return 0

    monkeypatch.setattr("qa_tool.cli.cli.launch_webapp", fake_launch)

    main(
        [
            "serve",
            "--settings",
            str(settings_path),
            "--allow-unsafe-pickle",
            "--",
            "--server.port=8600",
        ]
    )

    assert captured_arguments == [
        "--server.port=8600",
        "--server.address=127.0.0.1",
        "--",
        "--settings",
        str(settings_path),
        "--allow-unsafe-pickle",
    ]


def test_serve_restricts_unsafe_pickle_to_loopback(monkeypatch: pytest.MonkeyPatch) -> None:
    """Unsafe pickle rendering cannot be launched on a public bind address."""
    monkeypatch.setattr("qa_tool.cli.cli.launch_webapp", lambda _: 0)

    with pytest.raises(SystemExit, match="1"):
        main(["serve", "--allow-unsafe-pickle", "--", "--server.address=0.0.0.0"])


def test_default_formats_do_not_require_png_dependencies(database_path: Path, tmp_path: Path) -> None:
    """A standard CLI invocation defaults to formats supported by the base installation."""
    output_dir = tmp_path / "default-formats"
    main(
        [
            "report",
            "models",
            "h2",
            "--database",
            str(database_path),
            "--output-dir",
            str(output_dir),
            "--metric",
            "density",
        ]
    )

    assert (output_dir / "model_h2_density.html").exists()
    assert (output_dir / "model_h2_density.csv").exists()
    assert (output_dir / "model_h2_density.parquet").exists()
    assert not (output_dir / "model_h2_density.png").exists()


def test_png_request_reports_missing_optional_dependencies(
    database_path: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An explicit PNG request fails early with installation instructions."""
    monkeypatch.setattr("qa_tool.cli.rendering.find_spec", lambda _name: None)

    with pytest.raises(SystemExit, match="1"):
        main(
            [
                "report",
                "models",
                "h2",
                "--database",
                str(database_path),
                "--output-dir",
                str(tmp_path),
                "--format",
                "png",
            ]
        )

    captured = capsys.readouterr()
    assert "qa-tool[png]" in captured.out + captured.err


def test_models_report_prints_table_and_writes_plot(
    database_path: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The models report renders a Rich table and interactive model plots."""
    output_dir = tmp_path / "plots"
    run_cli(database_path, output_dir, ["report", "models", "h2", "co2"])
    assert "h2 (2 runs)" in capsys.readouterr().out
    assert (output_dir / "model_h2_density.html").exists()
    assert (output_dir / "model_co2_density.html").exists()
    assert (output_dir / "model_h2_density.csv").exists()
    assert (output_dir / "model_h2_density_table.parquet").exists()


def test_versions_report_writes_version_and_cdf_plots(
    database_path: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The versions report emits model tables plus both plots from the web view."""
    output_dir = tmp_path / "plots"
    run_cli(
        database_path,
        output_dir,
        ["report", "versions", "v1.0.0", "v2.0.0", "--cdf-version", "v2.0.0"],
    )
    assert "v2.0.0 (2 runs)" in capsys.readouterr().out
    assert (output_dir / "versions_density.html").exists()
    assert (output_dir / "version_cdf_v2.0.0_density.html").exists()
    assert (output_dir / "versions_density.csv").exists()
    assert (output_dir / "versions_density_table.csv").exists()


def test_compare_versions_writes_recoverable_snapshot(
    database_path: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Version comparison records inputs, results, and a standalone report together."""
    archive_dir = tmp_path / "archive"
    main(
        [
            "compare",
            "versions",
            "v1.0.0",
            "v2.0.0",
            "--database",
            str(database_path),
            "--archive-dir",
            str(archive_dir),
            "--metric",
            "density",
        ]
    )
    assert "Saved comparison" in capsys.readouterr().out
    snapshot = next(archive_dir.iterdir())
    assert (snapshot / "manifest.json").exists()
    assert (snapshot / "runs.parquet").exists()
    assert (snapshot / "comparison.parquet").exists()
    assert (snapshot / "report.html").exists()
    assert (snapshot / "checksums.sha256").exists()


def test_compare_models_writes_snapshot(
    database_path: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Model collection comparison reports differences and saves the full inputs."""
    archive_dir = tmp_path / "archive"
    main(
        [
            "compare",
            "models",
            "--base",
            "h2",
            "--test",
            "co2",
            "--database",
            str(database_path),
            "--archive-dir",
            str(archive_dir),
            "--metric",
            "density",
        ]
    )
    assert "Models co2 minus h2" in capsys.readouterr().out
    assert len(list(archive_dir.glob("*/manifest.json"))) == 1


def test_compare_models_rejects_empty_selections(database_path: Path, tmp_path: Path) -> None:
    """Unknown model groups fail without writing a meaningless NaN snapshot."""
    with pytest.raises(SystemExit, match="1"):
        main(
            [
                "compare",
                "models",
                "--base",
                "unknown",
                "--test",
                "co2",
                "--database",
                str(database_path),
                "--archive-dir",
                str(tmp_path / "archive"),
            ]
        )

    assert not (tmp_path / "archive").exists()


def test_compare_collections_supports_keyword_field_selection(
    database_path: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Collection comparison selects exact field values before rendering its outputs."""
    archive_dir = tmp_path / "archive"
    main(
        [
            "compare",
            "collections",
            "--field",
            "git_branch",
            "--base",
            "main",
            "--test",
            "release",
            "--database",
            str(database_path),
            "--archive-dir",
            str(archive_dir),
            "--metric",
            "density",
        ],
    )
    output = capsys.readouterr().out
    assert "release minus main" in output
    assert "Saved comparison" in output
    assert len(list(archive_dir.glob("*/comparison.parquet"))) == 1


def test_terse_collection_comparison_combines_all_metrics(
    database_path: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Terse collection comparison prints every metric in one delta-only table without artifacts."""
    output_dir = tmp_path / "plots"
    main(
        [
            "compare",
            "collections",
            "--field",
            "git_branch",
            "--base",
            "main",
            "--test",
            "release",
            "--terse",
            "--database",
            str(database_path),
        ]
    )
    output = capsys.readouterr().out
    assert "Deltas: git_branch exact" in output
    assert "density" in output
    assert "error" in output
    assert "difference (%)" in output
    assert not output_dir.exists()


def test_passing_version_gate_writes_clean_junit_and_snapshot(
    database_path: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A passing gate emits only JUnit on stdout and preserves its evidence."""
    archive_dir = tmp_path / "archive"
    policy = write_gate_policy(tmp_path, tolerance=1.0)

    main(
        [
            "check",
            "versions",
            "v1.0.0",
            "v2.0.0",
            "--policy",
            str(policy),
            "--database",
            str(database_path),
            "--archive-dir",
            str(archive_dir),
        ]
    )

    captured = capsys.readouterr()
    parsed = JUnitXml.fromfile(BytesIO(captured.out.encode()))
    suite = next(iter(parsed))
    snapshot = next(archive_dir.iterdir())
    assert suite.failures == 0
    assert "Saved gate snapshot" in captured.err
    assert (snapshot / "gate-policy.toml").read_text(encoding="utf-8") == policy.read_text(encoding="utf-8")
    assert (snapshot / "gate-results.xml").read_text(encoding="utf-8") == captured.out


def test_failing_gate_writes_junit_and_archive_before_exit_one(database_path: Path, tmp_path: Path) -> None:
    """Policy regressions use exit 1 without discarding their report or snapshot."""
    archive_dir = tmp_path / "archive"
    output = tmp_path / "gate.xml"
    policy = write_gate_policy(tmp_path, tolerance=0.1)

    with pytest.raises(SystemExit, match="1"):
        main(
            [
                "check",
                "versions",
                "v1.0.0",
                "v2.0.0",
                "--policy",
                str(policy),
                "--database",
                str(database_path),
                "--archive-dir",
                str(archive_dir),
                "--output",
                str(output),
            ]
        )

    suite = next(iter(JUnitXml.fromfile(output)))
    snapshot = next(archive_dir.iterdir())
    assert suite.failures == 2
    assert (snapshot / "gate-results.xml").read_text(encoding="utf-8") == output.read_text(encoding="utf-8")
    assert "FAILED" in (snapshot / "report.html").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "arguments",
    [
        ["models", "--base", "h2", "--test", "co2"],
        ["collections", "--field", "git_branch", "--base", "main", "--test", "release"],
    ],
)
def test_model_and_collection_gates_share_policy_evaluation(
    arguments: list[str], database_path: Path, tmp_path: Path
) -> None:
    """Every collection-selection gate produces standard JUnit output."""
    policy = write_gate_policy(tmp_path, tolerance=10.0)
    output = tmp_path / f"{arguments[0]}.xml"
    main(
        [
            "check",
            *arguments,
            "--policy",
            str(policy),
            "--database",
            str(database_path),
            "--archive-dir",
            str(tmp_path / f"{arguments[0]}-archive"),
            "--output",
            str(output),
        ]
    )

    assert next(iter(JUnitXml.fromfile(output))).failures == 0


def test_gate_configuration_errors_exit_two_without_archive(database_path: Path, tmp_path: Path) -> None:
    """Invalid policy inputs are distinct from evaluated policy failures."""
    policy = tmp_path / "invalid.toml"
    policy.write_text(
        'schema_version = 1\n[metrics.missing]\ndirection = "increase"\nabsolute_tolerance = 1\n',
        encoding="utf-8",
    )
    archive_dir = tmp_path / "archive"

    with pytest.raises(SystemExit, match="2"):
        main(
            [
                "check",
                "versions",
                "v1.0.0",
                "v2.0.0",
                "--policy",
                str(policy),
                "--database",
                str(database_path),
                "--archive-dir",
                str(archive_dir),
            ]
        )

    assert not archive_dir.exists()


def test_gate_output_requires_force_for_atomic_replacement(database_path: Path, tmp_path: Path) -> None:
    """Existing reports are preserved unless replacement is explicitly authorized."""
    policy = write_gate_policy(tmp_path, tolerance=1.0)
    output = tmp_path / "gate.xml"
    output.write_text("original", encoding="utf-8")
    archive_dir = tmp_path / "archive"
    arguments = [
        "check",
        "versions",
        "v1.0.0",
        "v2.0.0",
        "--policy",
        str(policy),
        "--database",
        str(database_path),
        "--archive-dir",
        str(archive_dir),
        "--output",
        str(output),
    ]

    with pytest.raises(SystemExit, match="2"):
        main(arguments)
    assert output.read_text(encoding="utf-8") == "original"
    assert not archive_dir.exists()

    main([*arguments, "--force"])
    assert next(iter(JUnitXml.fromfile(output))).failures == 0
    assert len(list(archive_dir.iterdir())) == 1


def test_compare_runs_and_archive_commands(
    database_path: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Run snapshots can be listed, verified, shown, and recovered as HTML."""
    archive_dir = tmp_path / "archive"
    main(
        [
            "compare",
            "runs",
            "a",
            "c",
            "--database",
            str(database_path),
            "--archive-dir",
            str(archive_dir),
            "--metric",
            "density",
        ]
    )
    snapshot_dir = next(archive_dir.iterdir())
    snapshot_id = snapshot_dir.name.rsplit("_", 1)[-1]
    assert "Run c minus a" in capsys.readouterr().out

    main(["archive", "list", "--archive-dir", str(archive_dir)])
    assert snapshot_id in capsys.readouterr().out

    settings_path = tmp_path / "analysis.toml"
    settings_path.write_text(
        f'[archive]\nsearch_paths = ["{tmp_path / "missing"}", "{archive_dir}"]\n',
        encoding="utf-8",
    )
    main(["archive", "list", "--settings", str(settings_path)])
    assert snapshot_id in capsys.readouterr().out

    main(["archive", "show", snapshot_id[:6], "--archive-dir", str(archive_dir)])
    assert '"comparison_type": "runs"' in capsys.readouterr().out
    main(["archive", "verify", snapshot_id, "--archive-dir", str(archive_dir)])
    assert "Verified comparison" in capsys.readouterr().out

    report = tmp_path / "recovered.html"
    main(
        [
            "archive",
            "export",
            snapshot_id,
            "--archive-dir",
            str(archive_dir),
            "--output",
            str(report),
        ]
    )
    assert report.exists()


def test_breakdown_command_writes_plot(database_path: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """The breakdown command prints source values and writes an interactive donut plot."""
    output_dir = tmp_path / "plots"
    run_cli(database_path, output_dir, ["report", "breakdown", "--by", "model"])
    assert "sum_density by model" in capsys.readouterr().out
    assert (output_dir / "breakdown_model_sum_density.html").exists()


def test_breakdown_command_defaults_to_run_counts(
    database_path: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Omitting the breakdown metric produces run counts and one chart for every numeric metric."""
    output_dir = tmp_path / "plots"
    main(
        [
            "report",
            "breakdown",
            "--by",
            "version",
            "--database",
            str(database_path),
            "--output-dir",
            str(output_dir),
            "--format",
            "html",
            "--format",
            "csv",
        ]
    )
    assert "run_count by version" in capsys.readouterr().out
    assert (output_dir / "breakdown_version_run_count.html").exists()
    assert (output_dir / "breakdown_version_sum_density.html").exists()
    assert (output_dir / "breakdown_version_sum_error.html").exists()


def test_models_report_defaults_to_every_numeric_metric(database_path: Path, tmp_path: Path) -> None:
    """Omitting --metric writes one model plot per available numeric variable."""
    output_dir = tmp_path / "plots"
    main(
        [
            "report",
            "models",
            "h2",
            "--database",
            str(database_path),
            "--output-dir",
            str(output_dir),
            "--format",
            "html",
            "--format",
            "csv",
        ]
    )
    assert (output_dir / "model_h2_density.html").exists()
    assert (output_dir / "model_h2_error.html").exists()


def test_reports_print_destination_and_verbose_paths(
    database_path: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Normal reports show the destination while verbose mode lists every path."""
    quiet_output_dir = tmp_path / "quiet"
    command = [
        "report",
        "models",
        "h2",
        "--metric",
        "density",
        "--database",
        str(database_path),
        "--output-dir",
        str(quiet_output_dir),
        "--format",
        "html",
    ]
    main(command)
    normal_error = capsys.readouterr().err
    assert f"Wrote {quiet_output_dir / 'model_h2_density.html'}" in normal_error

    main(["--verbose", *command])
    verbose_error = capsys.readouterr().err
    assert "Wrote files:" in verbose_error
    assert str(quiet_output_dir / "model_h2_density.html") in verbose_error


@pytest.mark.parametrize("archive_format", ["tar.gz", "zip"])
def test_comparison_format_flags_and_portable_export(database_path: Path, tmp_path: Path, archive_format: str) -> None:
    """CLI overrides TOML table defaults and exports the selected complete archive."""
    import tarfile
    from zipfile import ZipFile

    from qa_tool.core.archive import list_comparison_archives

    root = tmp_path / "archive"
    settings = tmp_path / "analysis.toml"
    settings.write_text('[archive]\ndata_format = "csv"\narchive_format = "zip"\n')
    main(
        [
            "compare",
            "versions",
            "v1.0.0",
            "v2.0.0",
            "--database",
            str(database_path),
            "--archive-dir",
            str(root),
            "--settings",
            str(settings),
            "--data-format",
            "all",
            "--archive-format",
            archive_format,
        ]
    )
    archive = list_comparison_archives(root)[0]
    assert archive.manifest["data_format"] == "all"
    assert archive.manifest["archive_format"] == archive_format
    output = tmp_path / f"comparison.{archive_format}"
    main(["archive", "export", archive.snapshot_id, "--archive-dir", str(root), "--output", str(output)])
    if archive_format == "zip":
        with ZipFile(output) as bundle:
            names = bundle.namelist()
    else:
        with tarfile.open(output, "r:gz") as bundle:
            names = bundle.getnames()
    assert all(f"{archive.path.name}/comparison.{extension}" in names for extension in ("parquet", "json", "csv"))
