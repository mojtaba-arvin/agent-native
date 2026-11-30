"""Tests for the E-012 public probe transport and evidence classification."""

import io
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from conformance import Probe


class FakeResponse:
    def __init__(self, status, payload):
        self.status = status
        self.payload = payload

    def read(self, limit=-1):
        return self.payload[:limit]

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class E012ProbeTests(unittest.TestCase):
    def setUp(self):
        self.probe = Probe(
            "http://127.0.0.1:8000",
            {"tenant_a": "secret-a", "tenant_b": "secret-b", "read_only": "secret-ro"},
            "test-run",
        )

    @patch("conformance.urllib.request.urlopen")
    def test_valid_json_and_expected_status_are_recorded(self, urlopen):
        urlopen.return_value = FakeResponse(201, b'{"id":"item-1","title":"ok"}')
        result = self.probe.request("create", "POST", "/v1/items", 201,
                                    token="secret-a", body={"title": "ok"})
        self.assertEqual(result, {"id": "item-1", "title": "ok"})
        self.assertTrue(self.probe.checks[-1].passed)
        self.assertEqual(self.probe.checks[-1].actual_status, 201)
        self.assertNotIn("secret-a", repr(self.probe.checks))

    @patch("conformance.urllib.request.urlopen")
    def test_http_error_status_is_observed_not_transport_failure(self, urlopen):
        urlopen.side_effect = HTTPError(
            "http://127.0.0.1:8000/v1/items", 409, "conflict", {}, io.BytesIO(b'{"error":"conflict"}')
        )
        result = self.probe.request("conflict", "POST", "/v1/items", 409,
                                    token="secret-a", body={"title": "x"})
        self.assertEqual(result, {"error": "conflict"})
        self.assertTrue(self.probe.checks[-1].passed)

    @patch("conformance.urllib.request.urlopen")
    def test_wrong_status_fails_without_exposing_response_content(self, urlopen):
        urlopen.return_value = FakeResponse(500, b'{"error":"internal-secret-detail"}')
        result = self.probe.request("create", "POST", "/v1/items", 201,
                                    token="secret-a", body={"title": "x"})
        self.assertIsNone(result)
        self.assertFalse(self.probe.checks[-1].passed)
        self.assertEqual(self.probe.checks[-1].detail, "expected_201_got_500")
        self.assertNotIn("internal-secret-detail", repr(self.probe.checks))

    @patch("conformance.urllib.request.urlopen")
    def test_oversized_response_fails_closed(self, urlopen):
        urlopen.return_value = FakeResponse(200, b"x" * (1024 * 1024 + 1))
        result = self.probe.request("large", "GET", "/healthz", 200)
        self.assertIsNone(result)
        self.assertFalse(self.probe.checks[-1].passed)
        self.assertEqual(self.probe.checks[-1].detail, "response_exceeded_1MiB")


if __name__ == "__main__":
    unittest.main()
