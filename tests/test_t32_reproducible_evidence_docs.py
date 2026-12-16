from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_control_plane_workload_spec_requires_linked_request_evidence_artifacts():
    spec = (ROOT / "experiments/e002/control-plane-workload.md").read_text(encoding="utf-8")
    for marker in ("Summary JSON", "Request JSONL", "Run manifest JSON", "request-trace SHA-256"):
        assert marker in spec


def test_t32_evidence_index_does_not_claim_capacity_acceptance():
    index = (ROOT / "research/evidence-index.md").read_text(encoding="utf-8")
    assert "PR #256 was closed unmerged" in index
    assert "45321944902" in index
    assert "45321945103" in index
    assert "not a completed capacity result" in index
    assert "does not unblock Research issue #209" in index
