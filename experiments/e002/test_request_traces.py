from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from request_traces import write_request_traces


class RequestTraceWriterTests(unittest.TestCase):
    def test_serialization_is_deterministic_and_returns_sha256(self):
        records = [
            {"z": 1, "a": "first"},
            {"unicode": "café ☕", "nested": {"z": 2, "a": 1}},
        ]
        expected = (
            '{"a":"first","z":1}\n'
            '{"nested":{"a":1,"z":2},"unicode":"café ☕"}\n'
        ).encode("utf-8")

        with tempfile.TemporaryDirectory() as directory:
            first = Path(directory) / "first.jsonl"
            second = Path(directory) / "second.jsonl"
            result = write_request_traces(first, records)
            second_result = write_request_traces(second, records)

            self.assertEqual(first.read_bytes(), expected)
            self.assertEqual(result["sha256"], hashlib.sha256(expected).hexdigest())
            self.assertEqual(second_result["sha256"], result["sha256"])
            self.assertEqual(result["records"], 2)
            self.assertEqual(result["format"], "jsonl")
            self.assertEqual(result["schema_version"], 1)
            self.assertEqual(result["path"], first.as_posix())

    def test_empty_input_writes_empty_file_and_empty_sha256(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "empty.jsonl"
            result = write_request_traces(path, [])

            self.assertEqual(path.read_bytes(), b"")
            self.assertEqual(result["records"], 0)
            self.assertEqual(
                result["sha256"],
                hashlib.sha256(b"").hexdigest(),
            )

    def test_rejects_nan_and_infinite_numbers(self):
        invalid_records = [
            {"value": float("nan")},
            {"value": float("inf")},
            {"value": float("-inf")},
        ]
        for index, record in enumerate(invalid_records):
            with self.subTest(value=record["value"]):
                with tempfile.TemporaryDirectory() as directory:
                    path = Path(directory) / f"invalid-{index}.jsonl"
                    with self.assertRaises(ValueError):
                        write_request_traces(path, [record])

    def test_rejects_non_json_values(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "invalid.jsonl"
            with self.assertRaises(TypeError):
                write_request_traces(path, [{"value": object()}])

    def test_exclusive_create_never_overwrites_existing_artifact(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "existing.jsonl"
            original = b"existing evidence\n"
            path.write_bytes(original)

            with self.assertRaises(FileExistsError):
                write_request_traces(path, [{"new": "content"}])

            self.assertEqual(path.read_bytes(), original)

    def test_nested_parent_directories_are_created(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "nested" / "traces" / "output.jsonl"
            result = write_request_traces(path, [{"ok": True}])

            self.assertTrue(path.is_file())
            self.assertEqual(result["records"], 1)


if __name__ == "__main__":
    unittest.main()
