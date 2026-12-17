from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_process_recovery_decision_preserves_nightly_acceptance_semantics():
    decision = (ROOT / "docs/process-recovery-watchdog.md").read_text(encoding="utf-8")
    assert "seven-consecutive-night requirement" in decision
    assert "manual/recovery run is never counted as a scheduled-night pass" in decision
    assert "Process-health ratios are informational telemetry only" in decision
    assert "pause mechanism is retired" in decision


def test_process_recovery_decision_assigns_independent_gateway_watchdog():
    decision = (ROOT / "docs/process-recovery-watchdog.md").read_text(encoding="utf-8")
    assert "GitHub Agent Gateway" in decision
    assert "missed-run detection" in decision
    assert "bounded retry" in decision
    assert "idempotency" in decision
    assert "startup_failure" in decision


def test_process_recovery_decision_retires_pause_and_preserves_infrastructure_guardrails():
    decision = (ROOT / "docs/process-recovery-watchdog.md").read_text(encoding="utf-8")
    assert "No automatic or manual reactivation workflow" in decision
    assert "No paid capacity is provisioned without explicit approval" in decision
