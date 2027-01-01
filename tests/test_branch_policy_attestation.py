"""Tests for the destination-owned Bootstrap branch-policy attestation."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ATTESTATION_PATH = ROOT / ".github" / "branch-policy.json"
EXPECTED_BOUND_FILES = {
    ".agents/skills/branch-naming/SKILL.md",
    ".codex/hooks.json",
    ".github/hooks/branch-name-enforcement.json",
    ".github/workflows/branch-name-enforcement.yml",
    "docs/branch-naming-policy.md",
    "docs/governance/branch-naming.md",
    "scripts/agent_branch_name_hook.py",
    "scripts/branch_name_policy.py",
    "scripts/check_branch_name.py",
    "scripts/enforce_branch_name.py",
    "scripts/github-repository-bootstrap/pending_actions.py",
    "scripts/validate_branch_name.py",
}


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_destination_branch_policy_attestation_is_complete_and_current() -> None:
    attestation = json.loads(ATTESTATION_PATH.read_text(encoding="utf-8"))

    assert attestation["schema_version"] == 1
    assert set(attestation["bound_files"]) == EXPECTED_BOUND_FILES

    validator = attestation["validator"]
    assert validator["path"] == "scripts/validate_branch_name.py"
    assert attestation["bound_files"][validator["path"]] == validator["sha256"]

    for relative_path, expected_digest in attestation["bound_files"].items():
        assert _sha256(ROOT / relative_path) == expected_digest

    pattern = re.compile(attestation["branch_pattern"])
    template = attestation["preferred_branch_template"]
    assert template.count("{issue_number}") == 1

    spec = importlib.util.spec_from_file_location(
        "consumer_branch_validator", ROOT / validator["path"]
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    for issue_number in (1, 123456):
        branch_name = template.replace("{issue_number}", str(issue_number))
        assert pattern.fullmatch(branch_name)
        assert module.is_valid_branch_name(branch_name)

    assert module.is_valid_branch_name("work/issue-1-execution")
    assert not module.is_valid_branch_name("feat/issue-1")
