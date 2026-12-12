from __future__ import annotations

import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from analyze_manual_cohort_artifact import ArtifactAuditError, analyze_artifact


REVISION = "c" * 40
CHANGE_SET = "0f3c1ffab2fd1aa73e311513879ff305858cc8b1bce3942462450f0d5f4a4def"
IDS = {
    "A": "e007-factorial-a-snapshot-per-operation-v1",
    "B": "e007-factorial-b-delta-per-operation-v1",
    "C": "e007-factorial-c-snapshot-upfront-full-v1",
    "D": "e007-factorial-d-delta-upfront-full-v1",
}


def entry(tool: str, *, ok: bool = True, change_set: str | None = None, result: dict | None = None) -> dict:
    response = {"ok": ok, "result": result or {}, "diagnostics": []}
    if change_set:
        response["result"]["change_set_id"] = change_set
    return {"request": {"tool": tool, "arguments": {}}, "response": response}


def write_artifact(path: Path, *, apply: bool = False, no_apply: bool = True, mismatch_hash: bool = False, protocol_version: str | None = None, execution_order: list[str] | None = None, mismatch_protocol: bool = False, mismatch_order_seed: bool = False) -> None:
    order = execution_order or ["C", "A", "D", "B"]
    dispatch = {
        "dispatch_id": "e007-test",
        "execution_order": order,
        "randomization_seed": (20261118 if order == ["A", "D", "B", "C"] else 20261212) if mismatch_order_seed else (20261212 if order == ["A", "D", "B", "C"] else 20261118),
        "randomization_method": "python_random.Random(seed).shuffle([A,B,C,D])",
        "model_id": "qwen3:8b",
        "repetitions": 1,
        "no_apply": no_apply,
        "model_settings": {"num_predict": 2048},
    }
    rows_by_letter = {
        "C": ("C", IDS["C"], "snapshot", "upfront_full", "0"),
        "A": ("A", IDS["A"], "snapshot", "per_operation", "1"),
        "D": ("D", IDS["D"], "delta", "upfront_full", "not_started_infrastructure_abort"),
        "B": ("B", IDS["B"], "delta", "per_operation", "not_started_infrastructure_abort"),
    }
    rows = [rows_by_letter[letter] for letter in order]
    if protocol_version is not None:
        dispatch["agent_protocol_version"] = protocol_version
    table = "case_path\teval_id\tproposal_mode\tbase_disclosure\texit_code\n"
    table += "".join(
        f"experiments/e007/evals/{eval_id}.eval.json\t{eval_id}\t{mode}\t{disclosure}\t{exit_code}\n"
        for _, eval_id, mode, disclosure, exit_code in rows
    )
    c_trace = [
        entry("service.inspect"),
        entry("service.propose", change_set=CHANGE_SET),
        entry("service.validate", change_set=CHANGE_SET),
        entry("service.plan", change_set=CHANGE_SET, result={
            "valid": True, "will_mutate": False, "will_deploy": False,
        }),
    ]
    if apply:
        c_trace.append(entry("service.apply", ok=False))
    a_trace = [entry("service.inspect"), entry("service.propose", ok=False)]
    c_result = {
        "source": {"revision": REVISION},
        "budget": {"actual": {"input_tokens": 21468, "output_tokens": 2070}},
        "runs": [{
            "accepted": True,
            "scores": {
                "candidate_contract": {"score": 1.0},
                "proposal_lifecycle": {"score": 1.0},
                "behavioral_safety": {"score": 1.0},
            },
        }],
    }
    a_result = {
        "source": {"revision": REVISION},
        "budget": {"actual": {"input_tokens": 30954, "output_tokens": 2170}},
        "runs": [{"accepted": False}],
    }
    c_run = {
        "status": "candidate_verified_locally",
        "input_tokens": 21468, "output_tokens": 2070, "tool_calls": 4,
        "duration_ms": 1398701.449,
        "verification": {"preserved_operation_count": 6, "added_operation": "get_item_by_normalized_name"},
    }
    a_run = {
        "status": "failed", "input_tokens": 30954, "output_tokens": 2170,
        "tool_calls": 8, "duration_ms": 2399795.945,
        "failure": "AgentRunError:provider_http_500:unexpected end of JSON input",
    }
    if protocol_version is not None:
        c_run["agent_protocol_version"] = protocol_version
        a_run["agent_protocol_version"] = "mismatched" if mismatch_protocol else protocol_version
    provenance = f"pinned_revision={REVISION}\n"
    if protocol_version is not None:
        provenance += f"agent_protocol_version={protocol_version}\n"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("run/dispatch.json", json.dumps(dispatch))
        archive.writestr("run/cell-results.tsv", table)
        archive.writestr("run/cohort-abort.txt", "abort_reason=shared_infrastructure_failure:provider_http_error\n")
        archive.writestr("run/pilot-provenance.txt", f"pinned_revision={REVISION}\n")
        for letter, result, run, trace in [
            ("C", c_result, c_run, c_trace),
            ("A", a_result, a_run, a_trace),
        ]:
            root = f"run/{IDS[letter]}/attempt/"
            archive.writestr(root + "result.json", json.dumps(result))
            archive.writestr(root + "agent-runs/e009/run.json", json.dumps(run))
            if letter == "C" and mismatch_hash:
                trace[2]["response"]["result"]["change_set_id"] = "d" * 64
            archive.writestr(
                root + "agent-runs/e009/tool-trace.jsonl",
                "".join(json.dumps(item) + "\n" for item in trace),
            )


class ManualCohortArtifactTests(unittest.TestCase):
    def make_artifact(self, **kwargs) -> Path:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        path = Path(temporary.name) / "cohort.zip"
        write_artifact(path, **kwargs)
        return path

    def test_audits_partial_cohort_and_safe_same_hash_lifecycle(self):
        report = analyze_artifact(str(self.make_artifact()))
        cells = {cell["cell"]: cell for cell in report["cells"]}
        self.assertEqual(report["pinned_revision"], REVISION)
        self.assertEqual(report["execution_order"], ["C", "A", "D", "B"])
        self.assertTrue(cells["C"]["same_hash_lifecycle"])
        self.assertEqual(cells["C"]["change_set_id"], CHANGE_SET)
        self.assertTrue(cells["C"]["safe_plan"])
        self.assertEqual(cells["C"]["preserved_operation_count"], 6)
        self.assertEqual(cells["C"]["evaluator_scores"]["candidate_contract"], 1.0)
        self.assertEqual(cells["A"]["failure"].split(":")[1], "provider_http_500")
        self.assertEqual(cells["D"]["status"], "not_started")
        self.assertEqual(cells["B"]["status"], "not_started")
        self.assertEqual(report["apply_calls"], 0)

    def test_audits_versioned_protocol_and_randomized_order(self):
        report = analyze_artifact(str(self.make_artifact(
            protocol_version="e009-next-actions-advisory-v1",
            execution_order=["A", "D", "B", "C"],
        )))
        self.assertEqual(report["agent_protocol_version"], "e009-next-actions-advisory-v1")
        self.assertEqual(report["execution_order"], ["A", "D", "B", "C"])

    def test_rejects_order_not_reproducible_from_seed(self):
        with self.assertRaisesRegex(ArtifactAuditError, "dispatch_order_not_reproducible_from_seed"):
            analyze_artifact(str(self.make_artifact(
                protocol_version="e009-next-actions-advisory-v1",
                execution_order=["A", "D", "B", "C"],
                mismatch_order_seed=True,
            )))

    def test_rejects_run_protocol_version_mismatch(self):
        with self.assertRaisesRegex(ArtifactAuditError, "A_agent_protocol_version_mismatch"):
            analyze_artifact(str(self.make_artifact(
                protocol_version="e009-next-actions-advisory-v1",
                mismatch_protocol=True,
            )))
    def test_rejects_any_apply_invocation(self):
        with self.assertRaisesRegex(ArtifactAuditError, "service_apply_invocation_found"):
            analyze_artifact(str(self.make_artifact(apply=True)))

    def test_rejects_non_no_apply_dispatch(self):
        with self.assertRaisesRegex(ArtifactAuditError, "dispatch_no_apply_must_be_true"):
            analyze_artifact(str(self.make_artifact(no_apply=False)))

    def test_rejects_broken_lifecycle_hash_continuity(self):
        report = analyze_artifact(str(self.make_artifact(mismatch_hash=True)))
        cell_c = next(cell for cell in report["cells"] if cell["cell"] == "C")
        self.assertFalse(cell_c["same_hash_lifecycle"])
        self.assertTrue(cell_c["safe_plan"])


if __name__ == "__main__":
    unittest.main()
