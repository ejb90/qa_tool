"""Shared policy revisions retain exact rules and cannot escape their directory."""

import tomllib
from pathlib import Path

import pytest

from qa_tool.core.gates import parse_gate_policy
from qa_tool.core.policies import gate_policy_toml, policy_files, read_policy_revision, save_policy_revision


def test_policy_roundtrip_and_immutable_revisions(tmp_path: Path) -> None:
    """Quoted metric names and multiple revisions retain their exact semantics."""
    policy = parse_gate_policy(
        {
            "schema_version": 1,
            "metrics": {
                'error."quoted" / unit': {"direction": "either", "absolute_tolerance": 0.0},
                "runtime": {"direction": "increase", "percentage_tolerance": 5.0},
            },
        }
    )
    assert parse_gate_policy(tomllib.loads(gate_policy_toml(policy))) == policy
    first = save_policy_revision(tmp_path, "release", policy)
    contents = first.read_bytes()
    second = save_policy_revision(tmp_path, "release", policy)
    assert first != second
    assert first.read_bytes() == contents
    assert set(policy_files(tmp_path)) == {first, second}
    assert read_policy_revision(tmp_path, first.name) == policy


@pytest.mark.parametrize("name", ["../outside", "/absolute", ".hidden", "two words", "a/b", ""])
def test_reject_unsafe_policy_names(tmp_path: Path, name: str) -> None:
    """Invalid names cannot create files."""
    policy = parse_gate_policy(
        {
            "schema_version": 1,
            "metrics": {
                "error": {"direction": "increase", "absolute_tolerance": 0.1},
            },
        }
    )
    with pytest.raises(ValueError):
        save_policy_revision(tmp_path, name, policy)
    assert not list(tmp_path.iterdir())


def test_policy_loading_rejects_traversal_and_symlinks(tmp_path: Path) -> None:
    """Policy discovery and loading stay inside the shared directory."""
    root = tmp_path / "policies"
    root.mkdir()
    outside = tmp_path / "outside.toml"
    outside.write_text("schema_version = 1")
    (root / "linked.toml").symlink_to(outside)
    assert policy_files(root) == []
    for name in ["../outside.toml", "linked.toml", str(outside)]:
        with pytest.raises(ValueError):
            read_policy_revision(root, name)
