"""Ingest JSON run metadata and artifact directories into DuckDB."""

from qa_tool.ingest.core import ingest_run, ingest_runs

__all__ = ["ingest_run", "ingest_runs"]
