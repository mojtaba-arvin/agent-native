import copy
import unittest

from validate_manifest import validate_manifest


HASH = "a" * 64
MODEL = {"provider": "fixture-provider", "model_id": "fixture-model", "revision": "revision-1"}
TOKENIZER = {"id": "fixture-tokenizer", "revision": "tokenizer-revision-1"}
METRICS = {
    "input_tokens": "unavailable",
    "output_tokens": "unavailable",
    "tool_calls": "instrumented",
    "wall_time_ms": "monotonic_clock",
    "repair_loops": "instrumented",
    "task_completion": "independent_oracle",
    "human_intervention": "instrumented",
}


def trial(trial_id, protocol, disclosure):
    return {
        "trial_id": trial_id,
        "pair_id": "pair-1",
        "cohort": "constrained",
        "protocol": protocol,
        "disclosure": disclosure,
        "model": copy.deepcopy(MODEL),
        "tokenizer": copy.deepcopy(TOKENIZER),
        "generation": {"temperature": 0, "max_output_tokens": 512},
        "budget": {"input_tokens": 4096, "output_tokens": 512, "tool_calls": 20, "wall_time_ms": 60000},
        "randomization_seed": 1729,
        "stopping_rule_id": "stop-v1",
        "metrics": copy.deepcopy(METRICS),
        "unavailable_metric_reasons": {
            "input_tokens": "Provider usage metadata is not available in this fixture.",
            "output_tokens": "Provider usage metadata is not available in this fixture.",
        },
    }


def valid_manifest():
    return {
        "schema_version": "1.0",
        "experiment": "E-005",
        "run_plan_id": "fixture-plan-001",
        "source_revision": "b" * 40,
        "fixture_sha256": HASH,
        "task_set_sha256": "c" * 64,
        "catalog_sha256": "d" * 64,
        "environment": {
            "os": "linux",
            "architecture": "x86_64",
            "runtime": "python-3.12",
            "runner_class": "local_reproduction",
        },
        "repetitions": 3,
        "execution_allowed": False,
        "trials": [
            trial("trial-1", "structured_native", "progressive"),
            trial("trial-2", "json_rpc", "progressive"),
        ],
    }


class PreregistrationManifestTests(unittest.TestCase):
    def test_complete_fixture_manifest_is_valid(self):
        self.assertEqual(validate_manifest(valid_manifest()), [])

    def test_unpinned_source_and_content_hashes_fail_closed(self):
        manifest = valid_manifest()
        manifest["source_revision"] = "main"
        manifest["fixture_sha256"] = "not-a-hash"
        errors = validate_manifest(manifest)
        self.assertIn("SOURCE_REVISION_UNPINNED", errors)
        self.assertIn("CONTENT_HASH_INVALID", errors)

    def test_pair_must_hold_model_fixture_budget_and_stopping_rule_constant(self):
        manifest = valid_manifest()
        manifest["trials"][1]["model"]["revision"] = "different-model-revision"
        manifest["trials"][1]["budget"]["tool_calls"] = 99
        self.assertIn("PAIR_METADATA_MISMATCH", validate_manifest(manifest))

    def test_pair_must_change_exactly_one_comparison_dimension(self):
        manifest = valid_manifest()
        manifest["trials"][1]["disclosure"] = "upfront"
        self.assertIn("PAIR_CHANGES_MULTIPLE_DIMENSIONS", validate_manifest(manifest))

    def test_duplicate_trial_ids_and_incomplete_pairs_are_rejected(self):
        manifest = valid_manifest()
        manifest["trials"][1]["trial_id"] = manifest["trials"][0]["trial_id"]
        self.assertIn("TRIAL_ID_INVALID_OR_DUPLICATE", validate_manifest(manifest))
        manifest["trials"].pop()
        self.assertIn("TRIALS_INCOMPLETE", validate_manifest(manifest))

    def test_hidden_oracle_material_is_rejected_recursively(self):
        manifest = valid_manifest()
        manifest["trials"][0]["generation"]["expected_outcomes"] = ["secret"]
        self.assertIn("HIDDEN_ORACLE_LEAKAGE", validate_manifest(manifest))

    def test_byte_counts_cannot_be_substituted_for_exact_token_usage(self):
        manifest = valid_manifest()
        manifest["trials"][0]["metrics"]["input_tokens"] = "utf8_bytes"
        self.assertIn("TOKEN_METRIC_MUST_BE_EXACT_OR_UNAVAILABLE", validate_manifest(manifest))

    def test_unavailable_token_metrics_require_explicit_reasons(self):
        manifest = valid_manifest()
        del manifest["trials"][0]["unavailable_metric_reasons"]["input_tokens"]
        self.assertIn("UNAVAILABLE_REASON_REQUIRED", validate_manifest(manifest))

    def test_execution_must_remain_disabled(self):
        manifest = valid_manifest()
        manifest["execution_allowed"] = True
        self.assertIn("EXECUTION_MUST_REMAIN_DISABLED", validate_manifest(manifest))

    def test_non_object_input_is_rejected(self):
        self.assertEqual(validate_manifest([]), ["MANIFEST_SHAPE"])


if __name__ == "__main__":
    unittest.main()
