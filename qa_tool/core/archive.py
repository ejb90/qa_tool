"""Durable, self-contained archives for QA comparisons."""

from __future__ import annotations

import base64
import getpass
import hashlib
import html
import json
import re
import shutil
import tarfile
import tempfile
import zipfile
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib.metadata import PackageNotFoundError, version
from io import BytesIO
from pathlib import Path
from typing import Any
from uuid import uuid4

import pandas as pd
import plotly.express as px
import plotly.io as pio
import pyarrow as pa
import pyarrow.csv as arrow_csv

from qa_tool.core.artifacts import ArtifactLimits, iter_artifact_files, local_artifact_candidates

ARCHIVE_SCHEMA_VERSION = 4
ARCHIVE_FORMATS = {"tar.gz": "application/gzip", "zip": "application/zip"}
DATA_FORMATS = ("parquet", "json", "csv", "all")


@dataclass(frozen=True)
class ComparisonArchive:
    """A comparison archive written to disk."""

    snapshot_id: str
    path: Path
    manifest: dict[str, Any]


@dataclass(frozen=True)
class ArchiveOptions:
    """Validated defaults for comparison data and portable archive downloads."""

    archive_format: str = "tar.gz"
    data_format: str = "parquet"

    def __post_init__(self) -> None:
        """Reject unsupported formats before writing a snapshot."""
        if not isinstance(self.archive_format, str) or self.archive_format not in ARCHIVE_FORMATS:
            raise ValueError("archive_format must be tar.gz or zip")
        if not isinstance(self.data_format, str) or self.data_format not in DATA_FORMATS:
            raise ValueError("data_format must be parquet, json, csv, or all")

    @classmethod
    def from_mapping(cls, values: dict[str, Any]) -> ArchiveOptions:
        """Read optional TOML defaults while ignoring archive path settings."""
        return cls(values.get("archive_format", "tar.gz"), values.get("data_format", "parquet"))


def _write_archive_table(frame: pd.DataFrame, directory: Path, name: str, data_format: str) -> dict[str, str]:
    """Write the requested representations of one table with a typed CSV schema."""
    files = {}
    formats = DATA_FORMATS[:-1] if data_format == "all" else (data_format,)
    for format_name in formats:
        filename = f"{name}.{format_name}"
        path = directory / filename
        if format_name == "parquet":
            frame.to_parquet(path, index=False)
        elif format_name == "json":
            frame.to_json(path, orient="table", index=False, date_format="iso", date_unit="ns", double_precision=15)
        else:
            null_marker = f"~{uuid4().hex[:6]}~"
            while frame.astype(str).eq(null_marker).any().any():
                null_marker = f"~{uuid4().hex[:6]}~"
            frame.to_csv(path, index=False, na_rep=null_marker)
            schema = pa.Table.from_pandas(frame, preserve_index=False).schema
            schema_name = f"{name}.schema.json"
            (directory / schema_name).write_text(
                json.dumps(
                    {
                        "arrow_schema": base64.b64encode(schema.serialize().to_pybytes()).decode(),
                        "null_marker": null_marker,
                    }
                ),
                encoding="utf-8",
            )
            files[f"{name}_schema"] = schema_name
        files[f"{name}_{format_name}"] = filename
    files[name] = files[f"{name}_{formats[0]}"]
    return files


def read_archive_table(archive: ComparisonArchive, name: str) -> pd.DataFrame:
    """Read current or legacy snapshot tables in their recorded data format."""
    if name not in {"runs", "comparison"}:
        raise ValueError("Unknown comparison archive table")
    files = archive.manifest.get("files", {})
    filename = files.get(name, files.get(f"{name}_parquet", f"{name}.parquet"))

    def confined(filename: str) -> Path:
        path = (archive.path / filename).resolve()
        if archive.path.resolve() not in path.parents:
            raise ValueError("Unsafe comparison archive table path")
        return path

    path = confined(filename)
    if path.suffix == ".parquet":
        return pd.read_parquet(path)
    if path.suffix == ".json":
        return pd.read_json(path, orient="table")
    if path.suffix == ".csv":
        metadata = json.loads(confined(files[f"{name}_schema"]).read_text(encoding="utf-8"))
        schema = pa.ipc.read_schema(pa.BufferReader(base64.b64decode(metadata["arrow_schema"])))
        return arrow_csv.read_csv(
            path,
            convert_options=arrow_csv.ConvertOptions(
                column_types=schema,
                null_values=[metadata["null_marker"]],
                strings_can_be_null=True,
            ),
        ).to_pandas()
    raise ValueError("Unsupported comparison archive table format")


def _safe_name(value: str) -> str:
    """Return a short filesystem-safe name."""
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", str(value)).strip("_") or "comparison"


def _package_version() -> str:
    """Return the installed package version, including editable checkouts."""
    try:
        return version("qa-tool")
    except PackageNotFoundError:
        return "unknown"


def _uid_values(runs: pd.DataFrame) -> list[str]:
    """Return stable run identifiers when the input provides them."""
    if "uid" not in runs:
        return []
    return runs["uid"].dropna().astype(str).tolist()


def local_artifact_paths(runs: pd.DataFrame, artifact_root: str | Path = "") -> dict[str, Path]:
    """Resolve confined local artifact paths for recorded runs."""
    resolved = {}
    for _, run in runs.iterrows():
        uid = str(run.get("uid", ""))
        candidates = local_artifact_candidates(run, artifact_root)
        if path := next((candidate for candidate in candidates if candidate.exists()), None):
            resolved[uid] = path
    return resolved


def _sha256(path: Path) -> str:
    """Calculate a file's SHA-256 digest."""
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _report_html(manifest: dict[str, Any], comparison: pd.DataFrame, runs: pd.DataFrame) -> str:
    """Build a standalone, dependency-free HTML report."""
    title = html.escape(
        f"{manifest['comparison_type'].replace('_', ' ').title()}: {manifest['test_label']} vs {manifest['base_label']}"
    )
    metadata = pd.DataFrame(
        [
            ("Snapshot ID", manifest["snapshot_id"]),
            ("Created", manifest["created_at"]),
            ("Created by", manifest["created_by"]),
            ("QA Tool version", manifest["qa_tool_version"]),
            ("Base", manifest["base_label"]),
            ("Test", manifest["test_label"]),
            ("Metrics", ", ".join(manifest["metrics"])),
        ],
        columns=["Item", "Value"],
    )
    styles = """
body { font-family: system-ui, sans-serif; margin: 2rem; color: #202124; }
h1, h2 { margin-top: 1.5rem; }
table { border-collapse: collapse; width: 100%; font-size: 0.9rem; }
th, td { border: 1px solid #d8dce2; padding: 0.4rem 0.55rem; text-align: left; }
th { background: #f2f4f7; position: sticky; top: 0; }
.scroll { overflow-x: auto; }
code { background: #f2f4f7; padding: 0.1rem 0.25rem; }
""".strip()
    figures = []
    if {"model", "metric", "percent_difference"}.issubset(comparison.columns):
        for metric in comparison["metric"].dropna().unique():
            data = comparison[comparison["metric"] == metric]
            figures.append(
                px.bar(
                    data,
                    x="model",
                    y="percent_difference",
                    error_y="percent_uncertainty" if "percent_uncertainty" in data else None,
                    title=f"{metric}: test minus base (%)",
                )
            )
    elif {"metric", "percent_difference"}.issubset(comparison.columns):
        figures.append(px.bar(comparison, x="metric", y="percent_difference", title="Test minus base (%)"))
    elif {"metric", "bottom_minus_top"}.issubset(comparison.columns):
        figures.append(px.bar(comparison, x="metric", y="bottom_minus_top", title="Bottom minus top"))
    plot_html = "".join(
        pio.to_html(figure, full_html=False, include_plotlyjs=index == 0) for index, figure in enumerate(figures)
    )
    plot_section = f"<h2>Plots</h2>{plot_html}" if plot_html else ""
    gate = manifest.get("gate")
    gate_section = ""
    if isinstance(gate, dict):
        failures = gate.get("failures", [])
        failure_items = "".join(f"<li>{html.escape(str(failure))}</li>" for failure in failures)
        failure_list = f"<ul>{failure_items}</ul>" if failure_items else "<p>No policy failures.</p>"
        gate_section = (
            "<h2>Regression gate</h2>"
            f"<p><strong>Status:</strong> {html.escape(str(gate.get('status', 'unknown')).upper())}; "
            f"passed: {html.escape(str(gate.get('passed', 0)))}; "
            f"failed: {html.escape(str(gate.get('failed', 0)))}</p>"
            f"{failure_list}"
        )
    return (
        "<!doctype html><html><head><meta charset='utf-8'>"
        f"<meta name='viewport' content='width=device-width,initial-scale=1'><title>{title}</title>"
        f"<style>{styles}</style></head><body><h1>{title}</h1>"
        "<p>This report is rendered from an immutable QA Tool comparison snapshot.</p>"
        f"<div class='scroll'>{metadata.to_html(index=False, escape=True)}</div>"
        f"{gate_section}"
        f"{plot_section}"
        f"<h2>Comparison</h2><div class='scroll'>{comparison.to_html(index=False, escape=True)}</div>"
        f"<h2>Recorded runs</h2><div class='scroll'>{runs.to_html(index=False, escape=True)}</div>"
        "</body></html>"
    )


def create_comparison_archive(
    archive_root: str | Path,
    *,
    comparison_type: str,
    base_label: str,
    test_label: str,
    base_runs: pd.DataFrame,
    test_runs: pd.DataFrame,
    comparison: pd.DataFrame,
    metrics: list[str],
    parameters: dict[str, Any] | None = None,
    artifact_paths: dict[str, Path] | None = None,
    artifact_limits: ArtifactLimits | None = None,
    gate_policy_text: str | None = None,
    gate_results_xml: str | None = None,
    gate_summary: dict[str, Any] | None = None,
    created_at: datetime | None = None,
    archive_format: str = "tar.gz",
    data_format: str = "parquet",
) -> ComparisonArchive:
    """Atomically write an immutable comparison archive and return its identity."""
    formats = ArchiveOptions(archive_format, data_format)
    artifact_limits = artifact_limits or ArtifactLimits()
    gate_values = (gate_policy_text, gate_results_xml, gate_summary)
    if any(value is not None for value in gate_values) and not all(value is not None for value in gate_values):
        raise ValueError("Gate archives require policy text, JUnit results, and a summary")
    timestamp = (created_at or datetime.now(UTC)).astimezone(UTC)
    snapshot_id = uuid4().hex[:12]
    root = Path(archive_root)
    root.mkdir(parents=True, exist_ok=True)
    directory_name = (
        f"{timestamp.strftime('%Y%m%dT%H%M%SZ')}_{_safe_name(comparison_type)}_"
        f"{_safe_name(base_label)}_to_{_safe_name(test_label)}_{snapshot_id}"
    )
    destination = root / directory_name
    temporary = Path(tempfile.mkdtemp(prefix=".qa-tool-archive-", dir=root))

    recorded_base = base_runs.copy()
    recorded_base.insert(0, "comparison_role", "base")
    recorded_test = test_runs.copy()
    recorded_test.insert(0, "comparison_role", "test")
    recorded_runs = pd.concat([recorded_base, recorded_test], ignore_index=True)
    manifest: dict[str, Any] = {
        "schema_version": ARCHIVE_SCHEMA_VERSION,
        "snapshot_id": snapshot_id,
        "created_at": timestamp.isoformat().replace("+00:00", "Z"),
        "created_by": getpass.getuser(),
        "qa_tool_version": _package_version(),
        "comparison_type": comparison_type,
        "base_label": str(base_label),
        "test_label": str(test_label),
        "base_run_uids": _uid_values(base_runs),
        "test_run_uids": _uid_values(test_runs),
        "metrics": list(metrics),
        "parameters": parameters or {},
        "artifacts": [],
        "archive_format": formats.archive_format,
        "data_format": formats.data_format,
        "files": {
            "report": "report.html",
            "checksums": "checksums.sha256",
        },
    }
    if gate_summary is not None:
        manifest["gate"] = gate_summary
        manifest["files"].update(
            {
                "gate_policy": "gate-policy.toml",
                "gate_results": "gate-results.xml",
            }
        )

    try:
        for run_uid, source in sorted((artifact_paths or {}).items()):
            source = Path(source)
            if not source.exists():
                continue
            relative_destination = Path("artifacts") / _safe_name(run_uid)
            artifact_destination = temporary / relative_destination
            artifact_destination.mkdir(parents=True, exist_ok=True)
            total_bytes = 0
            source_root = source.resolve() if source.is_dir() else source.resolve().parent
            for artifact_file in iter_artifact_files(source, artifact_limits):
                total_bytes += artifact_file.stat().st_size
                if total_bytes > artifact_limits.max_expanded_bytes:
                    raise ValueError(
                        f"Artifact selection exceeds max_expanded_bytes ({artifact_limits.max_expanded_bytes})"
                    )
                relative_file = artifact_file.relative_to(source_root)
                destination_file = artifact_destination / relative_file
                destination_file.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(artifact_file, destination_file)
            manifest["artifacts"].append(
                {"run_uid": str(run_uid), "source": str(source), "path": relative_destination.as_posix()}
            )
        manifest["files"].update(_write_archive_table(recorded_runs, temporary, "runs", formats.data_format))
        manifest["files"].update(_write_archive_table(comparison, temporary, "comparison", formats.data_format))
        if gate_policy_text is not None and gate_results_xml is not None:
            (temporary / "gate-policy.toml").write_text(gate_policy_text, encoding="utf-8")
            (temporary / "gate-results.xml").write_text(gate_results_xml, encoding="utf-8")
        (temporary / "manifest.json").write_text(
            json.dumps(manifest, indent=2, sort_keys=True, default=str) + "\n",
            encoding="utf-8",
        )
        (temporary / "report.html").write_text(
            _report_html(manifest, comparison, recorded_runs),
            encoding="utf-8",
        )
        checksummed_files = sorted(
            path.relative_to(temporary).as_posix()
            for path in temporary.rglob("*")
            if path.is_file() and path.name != "checksums.sha256"
        )
        checksum_text = "".join(f"{_sha256(temporary / name)}  {name}\n" for name in checksummed_files)
        (temporary / "checksums.sha256").write_text(checksum_text, encoding="utf-8")
        temporary.rename(destination)
    except Exception:
        shutil.rmtree(temporary, ignore_errors=True)
        raise

    return ComparisonArchive(snapshot_id=snapshot_id, path=destination, manifest=manifest)


def list_comparison_archives(archive_root: str | Path) -> list[ComparisonArchive]:
    """List valid archive manifests newest first, ignoring partial directories."""
    root = Path(archive_root)
    if not root.exists():
        return []
    archives = []
    for manifest_path in root.glob("*/manifest.json"):
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            archives.append(
                ComparisonArchive(
                    snapshot_id=str(manifest["snapshot_id"]),
                    path=manifest_path.parent,
                    manifest=manifest,
                )
            )
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return sorted(archives, key=lambda item: str(item.manifest.get("created_at", "")), reverse=True)


def list_comparison_archives_from_roots(archive_roots: list[str | Path]) -> list[ComparisonArchive]:
    """Merge archives from ordered roots, preferring the first copy of each snapshot."""
    archives_by_id = {}
    for archive_root in archive_roots:
        for archive in list_comparison_archives(archive_root):
            archives_by_id.setdefault(archive.snapshot_id, archive)
    return sorted(
        archives_by_id.values(),
        key=lambda item: str(item.manifest.get("created_at", "")),
        reverse=True,
    )


def find_comparison_archive(archive_root: str | Path, snapshot_id: str) -> ComparisonArchive:
    """Find one archive by a unique full or leading snapshot ID."""
    matches = [item for item in list_comparison_archives(archive_root) if item.snapshot_id.startswith(snapshot_id)]
    if not matches:
        raise ValueError(f"No comparison archive matches snapshot ID {snapshot_id!r}.")
    if len(matches) > 1:
        raise ValueError(f"Snapshot ID prefix {snapshot_id!r} is ambiguous.")
    return matches[0]


def find_comparison_archive_in_roots(archive_roots: list[str | Path], snapshot_id: str) -> ComparisonArchive:
    """Find one snapshot across ordered archive roots."""
    matches = [
        item for item in list_comparison_archives_from_roots(archive_roots) if item.snapshot_id.startswith(snapshot_id)
    ]
    if not matches:
        raise ValueError(f"No comparison archive matches snapshot ID {snapshot_id!r}.")
    if len(matches) > 1:
        raise ValueError(f"Snapshot ID prefix {snapshot_id!r} is ambiguous.")
    return matches[0]


def verify_comparison_archive(archive: ComparisonArchive) -> list[str]:
    """Return verification failures for an archive, or an empty list when valid."""
    checksum_path = archive.path / "checksums.sha256"
    if not checksum_path.is_file():
        return ["missing checksums.sha256"]
    failures = []
    for line in checksum_path.read_text(encoding="utf-8").splitlines():
        expected, separator, relative_name = line.partition("  ")
        relative_path = Path(relative_name)
        path = archive.path / relative_path
        if not separator or not relative_name:
            failures.append(f"invalid checksum line: {line}")
        elif not re.fullmatch(r"[0-9a-f]{64}", expected):
            failures.append(f"invalid checksum digest: {relative_name}")
        elif relative_path.is_absolute() or archive.path.resolve() not in path.resolve().parents:
            failures.append(f"unsafe checksum path: {relative_name}")
        elif not path.is_file():
            failures.append(f"missing {relative_name}")
        elif _sha256(path) != expected:
            failures.append(f"checksum mismatch: {relative_name}")
    return failures


def comparison_archive_bytes(archive: ComparisonArchive, archive_format: str | None = None) -> bytes:
    """Package a saved snapshot as tar.gz by default, with ZIP also available."""
    archive_format = archive_format or archive.manifest.get("archive_format", "tar.gz")
    ArchiveOptions(archive_format=archive_format)
    buffer = BytesIO()
    paths = sorted(path for path in archive.path.rglob("*") if path.is_file())
    if archive_format == "zip":
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as output:
            for path in paths:
                output.write(path, arcname=str(Path(archive.path.name) / path.relative_to(archive.path)))
    else:
        with tarfile.open(fileobj=buffer, mode="w:gz") as output:
            for path in paths:
                output.add(path, arcname=str(Path(archive.path.name) / path.relative_to(archive.path)), recursive=False)
    return buffer.getvalue()


def comparison_archive_zip(archive: ComparisonArchive) -> bytes:
    """Return a ZIP for callers explicitly requesting the legacy format."""
    return comparison_archive_bytes(archive, "zip")
