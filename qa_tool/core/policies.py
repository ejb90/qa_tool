"""Serialize and store immutable revisions of shared regression policies."""

from __future__ import annotations

import json
import os
import re
import tempfile
import tomllib
from pathlib import Path
from uuid import uuid4

from qa_tool.core.gates import GatePolicy, load_gate_policy, parse_gate_policy


def gate_policy_toml(policy: GatePolicy) -> str:
    """Serialize a validated policy, quoting arbitrary metric names as TOML keys."""
    lines = ["schema_version = 1", "", "[gate]", f'unmatched_models = "{policy.unmatched_models}"']
    for name, rule in policy.metrics:
        lines.extend(["", f"[metrics.{json.dumps(name, ensure_ascii=False)}]", f'direction = "{rule.direction}"'])
        for field in ("absolute_tolerance", "percentage_tolerance"):
            value = getattr(rule, field)
            if value is not None:
                lines.append(f"{field} = {value!r}")
    return "\n".join(lines) + "\n"


def policy_files(root: str | Path) -> list[Path]:
    """List shared policy revisions without following files outside their directory."""
    directory = Path(root).resolve()
    if not directory.exists():
        return []
    return sorted(
        (path for path in directory.glob("*.toml") if path.is_file() and not path.is_symlink()),
        key=lambda path: path.stat().st_mtime_ns,
        reverse=True,
    )


def save_policy_revision(root: str | Path, name: str, policy: GatePolicy) -> Path:
    """Atomically publish a new revision; never replace an existing shared policy."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}", name):
        raise ValueError(
            "Policy name must be 1-80 letters, digits, underscores or hyphens, starting with a letter or digit."
        )
    source = gate_policy_toml(policy)
    # Validate at the persistence boundary, including programmatically constructed policies.
    parse_gate_policy(tomllib.loads(source))
    directory = Path(root).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"{name}--{uuid4().hex}.toml"
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory, delete=False) as output:
            temporary = Path(output.name)
            output.write(source)
        os.replace(temporary, target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return target


def read_policy_revision(root: str | Path, filename: str) -> GatePolicy:
    """Load a selected revision confined to the configured policy directory."""
    directory = Path(root).resolve()
    path = directory / filename
    if path.name != filename or path.is_symlink() or path.resolve().parent != directory:
        raise ValueError("Select a policy file inside the configured policy directory.")
    return load_gate_policy(path)[0]
