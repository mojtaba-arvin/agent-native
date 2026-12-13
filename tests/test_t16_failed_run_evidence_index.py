from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_failed_t16_attempt_remains_invalid_in_evidence_index():
    index = (ROOT / "research/evidence-index.md").read_text(encoding="utf-8")
    assert "44888091215" in index
    assert "Invalid / failed diagnostic; not measured" in index
    assert "0 valid measured runs" in index
    assert "no runtime selection" in index
