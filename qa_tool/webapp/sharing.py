"""Automatically persist comparison view settings behind short, shareable URLs."""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any
from uuid import uuid4

import streamlit as st

SHARED_VIEWS = {"models", "versions", "compare_versions", "compare_collection", "compare_run"}
MAX_LINK_BYTES = 64 * 1024


@dataclass
class SharedView:
    """State registered by controls in the current render only."""

    pending: dict[str, Any] | None = None
    keys: set[str] = field(default_factory=set)
    unavailable: bool = False


_active: ContextVar[SharedView | None] = ContextVar("shared_view", default=None)


def _encode(value: object) -> object:
    if isinstance(value, date):
        return {"date": value.isoformat()}
    if isinstance(value, (list, tuple)):
        return [_encode(item) for item in value]
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float) and math.isfinite(value):
        return value
    if hasattr(value, "item"):
        return _encode(value.item())
    raise ValueError("Unsupported shared selection value")


def save_view(root: str | Path, view: str, widgets: dict[str, Any]) -> str:
    """Write content-addressed settings atomically; identical settings reuse their ID."""
    if view not in SHARED_VIEWS:
        raise ValueError("Unsupported shared view")
    payload = json.dumps({"version": 1, "view": view, "widgets": _encode_mapping(widgets)}, sort_keys=True).encode()
    if len(payload) > MAX_LINK_BYTES:
        raise ValueError("Comparison selections exceed the sharing size limit")
    identifier = hashlib.sha256(payload).hexdigest()[:32]
    directory = Path(root) / "view-links"
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"{identifier}.json"
    if not target.exists():
        temporary = directory / f".{uuid4().hex}.tmp"
        try:
            temporary.write_bytes(payload)
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)
    return identifier


def _encode_mapping(widgets: dict[str, Any]) -> dict[str, Any]:
    return {key: _encode(value) for key, value in widgets.items()}


def load_view(roots: list[str | Path], identifier: str, view: str) -> dict[str, Any]:
    """Read bounded, verified JSON without interpreting IDs as filesystem paths."""
    if not re.fullmatch(r"[0-9a-f]{32}", identifier):
        raise ValueError("Invalid comparison link ID")
    for root in roots:
        path = Path(root) / "view-links" / f"{identifier}.json"
        if not path.is_file():
            continue
        with path.open("rb") as source:
            payload = source.read(MAX_LINK_BYTES + 1)
        if len(payload) > MAX_LINK_BYTES or hashlib.sha256(payload).hexdigest()[:32] != identifier:
            raise ValueError("Comparison link settings failed verification")
        document = json.loads(payload)
        if (
            not isinstance(document, dict)
            or document.get("version") != 1
            or document.get("view") != view
            or not isinstance(document.get("widgets"), dict)
        ):
            raise ValueError("Comparison link does not match this view")
        return document["widgets"]
    raise ValueError("Comparison link was not found in this app's saved views")


def shared_key(
    key: str,
    options: Iterable[Any] | None = None,
    *,
    kind: str = "choice",
    minimum: date | float | None = None,
    maximum: date | float | None = None,
) -> str:
    """Register an explicit widget and safely restore its value before it is created."""
    active = _active.get()
    if active is None:
        return key
    active.keys.add(key)
    if active.pending is None:
        return key
    if key not in active.pending:
        st.session_state.pop(key, None)
        return key
    value = active.pending[key]
    valid = False
    if kind == "dates":
        try:
            value = tuple(date.fromisoformat(item["date"]) for item in value)
            valid = len(value) <= 2 and all(minimum <= item <= maximum for item in value)
        except (KeyError, TypeError, ValueError):
            pass
    elif kind == "multi":
        valid = isinstance(value, list) and all(item in list(options) for item in value)
    elif kind == "text":
        valid = isinstance(value, str)
    elif kind == "bool":
        valid = isinstance(value, bool)
    elif kind == "number":
        valid = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
        valid = valid and (minimum is None or value >= minimum) and (maximum is None or value <= maximum)
    else:
        valid = value in list(options) if options is not None else False
    if valid:
        st.session_state[key] = value
    else:
        st.session_state.pop(key, None)
        active.unavailable = True
    return key


@contextmanager
def shared_view(settings: dict[str, Any], view: str) -> Iterator[None]:
    """Restore incoming settings, then update the URL after the active view renders."""
    if view not in SHARED_VIEWS:
        if "selection" in st.query_params:
            del st.query_params["selection"]
        yield
        return
    archive = settings.get("archive", {})
    root = archive.get("save_path", "qa_tool_archive")
    roots = list(dict.fromkeys([root, *archive.get("search_paths", [root])]))
    identifier = st.query_params.get("selection")
    marker = (view, identifier)
    active = SharedView()
    if identifier and marker != st.session_state.get("_shared_view_marker"):
        try:
            active.pending = load_view(roots, identifier, view)
        except (OSError, ValueError, TypeError) as error:
            st.warning(f"Could not restore shared comparison: {error}. Showing current defaults.")
            active.pending = {}
    token = _active.set(active)
    try:
        yield
    finally:
        _active.reset(token)
    if active.unavailable:
        st.warning("Some shared selections are no longer available in this database and were reset to defaults.")
    if st.query_params.get("view") != view:
        st.query_params.pop("selection", None)
        return
    widgets = {key: st.session_state[key] for key in active.keys if key in st.session_state}
    try:
        identifier = save_view(root, view, widgets)
    except (OSError, ValueError, TypeError) as error:
        st.query_params.pop("selection", None)
        st.warning(f"Could not create a sharing link: {error}")
        return
    if st.query_params.get("selection") != identifier:
        st.query_params["selection"] = identifier
    st.session_state["_shared_view_marker"] = (view, identifier)
    st.caption("Link ready — copy the browser address to share these selections. Results use the current database.")
