from __future__ import annotations

import unittest

from provider_toolcall_diagnostic import classify_provider_failure


def evidence():
    return {
        "cell": {
            "failure": "provider_http_500",
            "http_status": 500,
            "tool": "service.propose",
            "error": "llama-server returned invalid tool call arguments: unexpected end of JSON input",
        },
        "generation": {
            "num_predict": 2048,
            "failed_request_eval_tokens": 2048,
            "failed_response_body_captured": False,
        },
    }


class ProviderToolcallDiagnosticTests(unittest.TestCase):
    def test_exact_generation_cap_is_correlated_not_proven(self):
        result = classify_provider_failure(evidence())
        self.assertEqual(result["classification"], "generation_limit_correlated")
        self.assertEqual(result["causal_status"], "strongly_supported_not_proven")

    def test_below_cap_does_not_get_labeled_as_truncation(self):
        sample = evidence()
        sample["generation"]["failed_request_eval_tokens"] = 2047
        result = classify_provider_failure(sample)
        self.assertEqual(result["classification"], "generation_limit_not_demonstrated")
        self.assertEqual(result["causal_status"], "not_supported")

    def test_unrelated_tool_failure_is_not_relabelled(self):
        sample = evidence()
        sample["cell"]["tool"] = "service.inspect"
        result = classify_provider_failure(sample)
        self.assertEqual(result["classification"], "unclassified_provider_failure")

    def test_timeout_is_not_relabelled_as_generation_limit(self):
        sample = evidence()
        sample["cell"]["failure"] = "provider_timeout"
        sample["cell"]["error"] = "request deadline exceeded"
        result = classify_provider_failure(sample)
        self.assertEqual(result["classification"], "unclassified_provider_failure")

    def test_missing_generation_measurement_stays_unknown(self):
        sample = evidence()
        sample["generation"]["failed_request_eval_tokens"] = None
        result = classify_provider_failure(sample)
        self.assertEqual(result["classification"], "insufficient_evidence")

    def test_over_cap_measurement_is_treated_as_contradictory(self):
        sample = evidence()
        sample["generation"]["failed_request_eval_tokens"] = 2049
        result = classify_provider_failure(sample)
        self.assertEqual(result["classification"], "contradictory_generation_evidence")


if __name__ == "__main__":
    unittest.main()
