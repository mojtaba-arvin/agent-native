from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_recovery_preflight_is_explicitly_dispatched_and_read_only():
    workflow = (ROOT / ".github/workflows/process-recovery-preflight.yml").read_text(encoding="utf-8")
    assert "  workflow_dispatch:" in workflow
    assert "  schedule:" not in workflow
    assert "  workflow_run:" not in workflow
    assert "permissions:\n  contents: read" in workflow
    assert "NEW_WORK_PAUSED" not in workflow


def test_recovery_preflight_binds_evidence_to_request_and_source_sha():
    workflow = (ROOT / ".github/workflows/process-recovery-preflight.yml").read_text(encoding="utf-8")
    assert "recovery_request_id:" in workflow
    assert "source_sha:" in workflow
    assert '[[ "$EXPECTED_SHA" == "$ACTUAL_SHA" ]]' in workflow
    assert '"expected_sha"' in workflow
    assert '"run_id"' in workflow
    assert "upload-artifact@v4" in workflow


def test_recovery_preflight_collects_diagnostics_without_running_product_acceptance():
    workflow = (ROOT / ".github/workflows/process-recovery-preflight.yml").read_text(encoding="utf-8")
    assert "docker info" in workflow
    assert "findmnt" in workflow
    assert "df" in workflow
    assert "acceptance/*.sh" not in workflow
