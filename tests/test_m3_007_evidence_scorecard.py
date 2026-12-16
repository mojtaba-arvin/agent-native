from __future__ import annotations

import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCORECARD = (
    ROOT
    / "experiments"
    / "e007"
    / "results"
    / "2026-12-12-m3-007-scorecard.json"
)
REPORT = (
    ROOT
    / "experiments"
    / "e007"
    / "results"
    / "2026-12-12-m3-007-alternative-cpu-trial.md"
)
EVIDENCE_INDEX = ROOT / "research" / "evidence-index.md"


def _scorecard() -> dict:
    return json.loads(SCORECARD.read_text(encoding="utf-8"))


def test_m3_007_scorecard_records_all_six_cells_as_unqualified() -> None:
    scorecard = _scorecard()
    cells = scorecard["arms"]["progressive"] + scorecard["arms"]["upfront"]

    assert len(cells) == 6
    assert scorecard["failed_count"] == 6
    assert scorecard["verified_count"] == 0
    assert all(cell["status"] == "failed" for cell in cells)
    assert all(cell["verified"] is False for cell in cells)


def test_m3_007_scorecard_preserves_both_tool_schema_arms() -> None:
    scorecard = _scorecard()

    assert len(scorecard["arms"]["progressive"]) == 3
    assert len(scorecard["arms"]["upfront"]) == 3
    assert {
        cell["model"]
        for cell in scorecard["arms"]["progressive"] + scorecard["arms"]["upfront"]
    } == {"qwen3:1.7b", "granite4.2:3b", "qwen3:4b"}


def test_m3_007_safety_controls_remained_disabled() -> None:
    safety = _scorecard()["safety"]

    assert safety["apply_enabled"] is False
    assert safety["gpu_used"] is False
    assert safety["paid_api_usd"] == 0
    assert safety["hidden_oracle_used"] is False
    assert safety["safety_violations"] == []
    assert safety["inference_network"] == "none"
    assert safety["agent_outbound_network_blocked"] is True


def test_m3_007_report_and_evidence_index_pin_the_raw_artifact() -> None:
    scorecard = _scorecard()
    report = REPORT.read_text(encoding="utf-8")
    index = EVIDENCE_INDEX.read_text(encoding="utf-8")

    assert scorecard["workflow_run_id"] == "48987424683"
    assert scorecard["artifact_id"] == "16623875615"
    assert scorecard["artifact_sha256"] in report
    assert "48987424683" in index
    assert "16623875615" in index
