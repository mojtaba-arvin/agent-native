from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_commit_history_review_records_execution_corrections():
    review = (ROOT / "research/commit-history-review-2026-11-18.md").read_text(encoding="utf-8")
    assert "Execution mistakes made during this work and safeguards" in review
    assert "stale conversational PR-status summary" in review
    assert "Re-read live PR state" in review
    assert "runner_result_missing" in review
