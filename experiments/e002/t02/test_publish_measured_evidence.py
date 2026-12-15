import hashlib
import importlib.util
import json
import os
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

MODULE_PATH = Path(__file__).with_name("publish-measured-evidence.py")
SPEC = importlib.util.spec_from_file_location("publish_measured_evidence", MODULE_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)

SOURCE = "a" * 40
IMAGE = "ghcr.io/mojtaba-arvin/agent-native-t02@sha256:" + "b" * 64
PREREG = {
    "status": "frozen", "source_sha": SOURCE, "image_ref": IMAGE,
    "pairs": [{"pair_id": f"pair-{i:02d}", "seed": f"seed-{i}", "candidate_order": ["rust", "go"]} for i in range(1, 11)]
}


class MeasuredEvidenceTests(unittest.TestCase):
    def make_evidence(self, root):
        (root / "preregistration.json").write_text(json.dumps(PREREG), encoding="utf-8")
        (root / "pairs.tsv").write_text("pair-01\tseed-1\trust\tgo\n", encoding="utf-8")
        pair = root / "pair-01"
        rust = pair / "rust"
        rust.mkdir(parents=True)
        (rust / "run_manifest.json").write_text(json.dumps({
            "status": "pass", "candidate": "rust", "pair_id": "pair-01",
            "host_fingerprint_sha256": "f" * 64, "host_probe_sha256": "d" * 64, "token_hmac_key_sha256": "e" * 64,
            "postgres": {"data_directory": "/var/lib/postgresql/16/main", "unix_socket_directories": "/var/run/postgresql"},
            "latency_ms": {"p99": 50}, "postgres_metrics_delta": {"database_counters": {"xact_commit": 10}},
        }), encoding="utf-8")
        (rust / "candidate_cgroup.json").write_text(json.dumps({"cpu_seconds_per_5000": 10}), encoding="utf-8")
        (rust / "postgres_cgroup.json").write_text(json.dumps({"cpu_seconds": 2}), encoding="utf-8")
        (rust / "request_schedule.json").write_text('{"schedule": []}', encoding="utf-8")
        (rust / "fixtures.json").write_text('{"item_ids": ["synthetic-1"]}', encoding="utf-8")
        (rust / "load").mkdir()
        (rust / "load" / "summary.json").write_text('{"counters": {"completed": 5000}}', encoding="utf-8")
        (rust / "load" / "raw_trace.jsonl").write_text('{"latency_ms": 1}\n', encoding="utf-8")
        return hashlib.sha256((root / "preregistration.json").read_bytes()).hexdigest()

    def test_strips_host_identifiers_and_creates_exact_archive(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "evidence"
            root.mkdir()
            prereg_sha = self.make_evidence(root)
            archive = Path(temp) / "bundle.tar.gz"
            result = MODULE.build_bundle(root, SOURCE, IMAGE, prereg_sha, "failed", "candidate_failed", "20261215T120000Z-abcdef123456", archive)
            self.assertTrue(archive.is_file())
            self.assertNotIn("host_fingerprint_sha256", result["manifest"]["files"])
            with __import__("tarfile").open(archive, "r:gz") as tar:
                payload = tar.extractfile("T02/20261215T120000Z-abcdef123456/pair-01/rust/run_manifest.json").read()
            self.assertNotIn(b"host_fingerprint_sha256", payload)
            self.assertNotIn(b"token_hmac_key_sha256", payload)
            self.assertNotIn(b"host_probe_sha256", payload)
            self.assertNotIn(b"data_directory", payload)
            self.assertNotIn(b"unix_socket_directories", payload)
            self.assertNotIn(b"/var/lib/", payload)
            self.assertNotIn(b"/var/run/", payload)

    def test_rejects_unknown_file_even_if_filename_looks_harmless(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "evidence"
            root.mkdir()
            prereg_sha = self.make_evidence(root)
            (root / "private-note.txt").write_text("do not publish", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "non-allow-listed"):
                MODULE.build_bundle(root, SOURCE, IMAGE, prereg_sha, "failed", "candidate_failed", "20261215T120000Z-abcdef123456", Path(temp) / "x.tar.gz")

    def test_rejects_credentials_in_raw_trace(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "evidence"
            root.mkdir()
            prereg_sha = self.make_evidence(root)
            (root / "pair-01/rust/load/raw_trace.jsonl").write_text('{"dsn":"postgresql://secret"}\n', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "non-allow-listed|credential"):
                MODULE.build_bundle(root, SOURCE, IMAGE, prereg_sha, "failed", "candidate_failed", "20261215T120000Z-abcdef123456", Path(temp) / "x.tar.gz")

    def test_completed_requires_all_twenty_candidate_records(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "evidence"
            root.mkdir()
            prereg_sha = self.make_evidence(root)
            with self.assertRaisesRegex(ValueError, "missing required evidence"):
                MODULE.build_bundle(root, SOURCE, IMAGE, prereg_sha, "completed", "none", "20261215T120000Z-abcdef123456", Path(temp) / "x.tar.gz")

    def test_upload_and_readback_are_verified(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "evidence"
            root.mkdir()
            prereg_sha = self.make_evidence(root)
            state = {"release": None, "data": {}, "next_id": 7}
            def fake_request(method, url, token, payload=None, content_type="application/vnd.github+json"):
                if method == "GET" and "/releases/tags/" in url:
                    raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
                if method == "POST" and url.endswith("/releases"):
                    state["release"] = {
                        "id": 7, "upload_url": "https://uploads.github.com/x/assets{?name,label}",
                        "html_url": "https://github.com/x/release", "assets": [],
                    }
                    return json.dumps(state["release"]).encode(), {}
                if method == "POST" and "uploads.github.com" in url:
                    asset_id = state["next_id"]
                    state["next_id"] += 1
                    state["data"][asset_id] = payload
                    asset = {
                        "id": asset_id, "name": url.split("name=", 1)[1], "state": "uploaded",
                        "size": len(payload), "browser_download_url": "https://github.com/x/asset/" + str(asset_id),
                    }
                    state["release"]["assets"].append(asset)
                    return json.dumps(asset).encode(), {}
                if method == "GET" and "/releases/assets/" in url:
                    return state["data"][int(url.rsplit("/", 1)[1])], {}
                if method == "PATCH" and url.endswith("/releases/7"):
                    state["release"]["body"] = payload["body"]
                    return json.dumps(state["release"]).encode(), {}
                raise AssertionError((method, url))
            with patch.dict(os.environ, {"GH_TOKEN": "test-token"}), patch.object(MODULE, "request", side_effect=fake_request):
                receipt = MODULE.publish(root, SOURCE, IMAGE, prereg_sha, "failed", "candidate_failed")
            archive_data = state["data"][7]
            receipt_data = state["data"][8]
            self.assertEqual(receipt["status"], "verified")
            self.assertEqual(receipt["asset_size"], len(archive_data))
            self.assertEqual(receipt["asset_sha256"], hashlib.sha256(archive_data).hexdigest())
            self.assertEqual(receipt["receipt_sha256"], hashlib.sha256(receipt_data).hexdigest())
            self.assertIn(receipt["receipt_sha256"], state["release"]["body"])
            receipt_document = json.loads(receipt_data)
            self.assertEqual(receipt_document["preregistration_sha256"], prereg_sha)

    def test_retry_reuses_run_id_and_existing_verified_asset(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "evidence"
            root.mkdir()
            prereg_sha = self.make_evidence(root)
            state = {"release": None, "data": {}, "uploads": 0}
            def fake_request(method, url, token, payload=None, content_type="application/vnd.github+json"):
                if method == "GET" and "/releases/tags/" in url:
                    if state["release"] is None:
                        raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
                    return json.dumps(state["release"]).encode(), {}
                if method == "POST" and url.endswith("/releases"):
                    state["release"] = {
                        "id": 9, "upload_url": "https://uploads.github.com/x/assets{?name,label}",
                        "html_url": "https://github.com/x/release", "assets": [],
                    }
                    return json.dumps(state["release"]).encode(), {}
                if method == "POST" and "uploads.github.com" in url:
                    state["uploads"] += 1
                    asset_id = 9 + state["uploads"] - 1
                    state["data"][asset_id] = payload
                    asset = {
                        "id": asset_id, "name": url.split("name=", 1)[1], "state": "uploaded",
                        "size": len(payload), "browser_download_url": "https://github.com/x/asset/" + str(asset_id),
                    }
                    state["release"]["assets"].append(asset)
                    return json.dumps(asset).encode(), {}
                if method == "GET" and "/releases/assets/" in url:
                    return state["data"][int(url.rsplit("/", 1)[1])], {}
                if method == "PATCH" and url.endswith("/releases/9"):
                    state["release"]["body"] = payload["body"]
                    return json.dumps(state["release"]).encode(), {}
                raise AssertionError((method, url))
            with patch.dict(os.environ, {"GH_TOKEN": "test-token"}), patch.object(MODULE, "request", side_effect=fake_request):
                first = MODULE.publish(root, SOURCE, IMAGE, prereg_sha, "failed", "candidate_failed")
                second = MODULE.publish(root, SOURCE, IMAGE, prereg_sha, "failed", "candidate_failed")
            self.assertEqual(first["run_id"], second["run_id"])
            self.assertEqual(state["uploads"], 2)
            self.assertEqual(first["asset_sha256"], second["asset_sha256"])
            self.assertEqual(first["receipt_sha256"], second["receipt_sha256"])

    def test_readback_mismatch_fails_closed(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "evidence"
            root.mkdir()
            prereg_sha = self.make_evidence(root)
            def fake_request(method, url, token, payload=None, content_type="application/vnd.github+json"):
                if method == "GET" and "/releases/tags/" in url:
                    raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
                if method == "POST" and url.endswith("/releases"):
                    return json.dumps({"upload_url": "https://uploads.github.com/x/assets{?name,label}", "html_url": "https://github.com/x/release", "assets": []}).encode(), {}
                if method == "POST" and "uploads.github.com" in url:
                    return json.dumps({"id": 7, "name": url.split("name=", 1)[1], "state": "uploaded", "size": len(payload), "browser_download_url": "https://github.com/x/asset"}).encode(), {}
                if method == "GET":
                    return b"tampered", {}
                raise AssertionError((method, url))
            with patch.dict(os.environ, {"GH_TOKEN": "test-token"}), patch.object(MODULE, "request", side_effect=fake_request):
                with self.assertRaisesRegex(RuntimeError, "read-back"):
                    MODULE.publish(root, SOURCE, IMAGE, prereg_sha, "failed", "candidate_failed")


if __name__ == "__main__":
    unittest.main()
