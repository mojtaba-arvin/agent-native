import contextlib
import hashlib
import io
import importlib.util
import json
import os
import subprocess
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
IMAGE = "ghcr.io/mojtaba-arvin/agent-native-t02@sha256:" + "a" * 64
def assert_receipt_schema(testcase, schema_path, document):
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    properties = schema["properties"]
    testcase.assertTrue(set(schema["required"]).issubset(document))
    if schema.get("additionalProperties") is False:
        testcase.assertLessEqual(set(document), set(properties))
    for key, rule in properties.items():
        if key not in document:
            continue
        value = document[key]
        if "const" in rule:
            testcase.assertEqual(value, rule["const"], key)
        if "enum" in rule:
            testcase.assertIn(value, rule["enum"], key)
        allowed_types = rule.get("type")
        if allowed_types is not None:
            allowed_types = allowed_types if isinstance(allowed_types, list) else [allowed_types]
            valid = (
                ("string" in allowed_types and isinstance(value, str))
                or ("integer" in allowed_types and isinstance(value, int) and not isinstance(value, bool))
                or ("null" in allowed_types and value is None)
            )
            testcase.assertTrue(valid, f"{key} has invalid type")
        if "pattern" in rule and isinstance(value, str):
            testcase.assertRegex(value, rule["pattern"], key)
        if "minimum" in rule:
            testcase.assertGreaterEqual(value, rule["minimum"], key)


RUN_ID = "20261215T120000Z-abcdef123456"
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
            "status": "pass", "candidate": "rust", "pair_id": "pair-01", "candidate_binary_path": "/home/runner/work/agent-native/agent-native/bin/candidate",
            "host_fingerprint_sha256": "f" * 64, "host_probe_sha256": "d" * 64, "token_hmac_key_sha256": "e" * 64,
            "postgres": {"data_directory": "/var/lib/postgresql/16/main", "unix_socket_directories": "/var/run/postgresql", "lease_token": "ephemeral-lease-secret", "lease_id": "lease-123"},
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
            self.assertNotIn(b"lease_token", payload)
            self.assertNotIn(b"ephemeral-lease-secret", payload)
            self.assertNotIn(b"candidate_binary_path", payload)
            self.assertNotIn(b"/home/runner", payload)
            self.assertNotIn(b"data_directory", payload)
            self.assertNotIn(b"unix_socket_directories", payload)
            self.assertNotIn(b"/var/lib/", payload)
            self.assertNotIn(b"/var/run/", payload)

    def test_rejects_unrecognized_private_host_paths(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "evidence"
            root.mkdir()
            prereg_sha = self.make_evidence(root)
            manifest_path = root / "pair-01/rust/run_manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["unexpected_path"] = "/home/runner/private-data"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "private host path"):
                MODULE.build_bundle(root, SOURCE, IMAGE, prereg_sha, "failed", "candidate_failed", "20261215T120000Z-abcdef123456", Path(temp) / "x.tar.gz")

    def test_rejects_non_lease_credential_fields(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "evidence"
            root.mkdir()
            prereg_sha = self.make_evidence(root)
            manifest_path = root / "pair-01/rust/run_manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["postgres"]["api_token"] = "must-not-be-published"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "disallowed credential field"):
                MODULE.build_bundle(root, SOURCE, IMAGE, prereg_sha, "failed", "candidate_failed", "20261215T120000Z-abcdef123456", Path(temp) / "x.tar.gz")

    def test_allows_registered_failure_assertion_artifacts_for_measured_and_warmup(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "evidence"
            root.mkdir()
            prereg_sha = self.make_evidence(root)
            for relative in (
                "pair-01/rust/failure_assertion_suite.json",
                "pair-01/rust/failure-assertions/cancellation_acknowledgement.json",
                "pair-01/rust/failure-assertions/cancel-paused.marker",
                "pair-01/rust/failure-assertions/cancel-paused.marker.count",
                "pair-01/rust-warmup/failure_assertion_suite.json",
                "pair-01/rust-warmup/failure-assertions/cancellation_acknowledgement.json",
            ):
                target = root / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("{}\n", encoding="utf-8")
            result = MODULE.build_bundle(
                root, SOURCE, IMAGE, prereg_sha, "failed", "candidate_failed",
                "20261215T120000Z-abcdef123456", Path(temp) / "bundle.tar.gz",
            )
            self.assertTrue(result["asset_size"] if "asset_size" in result else result["manifest"]["files"])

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
                        "id": 7, "tag_name": payload["tag_name"], "draft": False, "prerelease": False,
                        "body": payload["body"], "upload_url": "https://uploads.github.com/x/assets{?name,label}",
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
            assert_receipt_schema(
                self,
                Path(__file__).resolve().parents[3] / "schemas/t02-measured-evidence-receipt-v1.schema.json",
                receipt_document,
            )
            cleanup = RuntimeCleanupTests()
            runtime_root, resources = cleanup.make_state(temp)
            cohort_evidence = cleanup.make_complete_cohort(temp, runtime_root)
            calls, fake_run = cleanup.fake_docker(resources)
            with patch.object(MODULE.subprocess, "run", side_effect=fake_run):
                MODULE.cleanup_host_state(runtime_root, runtime_root / "preregistration.json", runtime_root, IMAGE, cohort_evidence)
            self.assertFalse(runtime_root.exists())
            self.assertEqual(calls[-2][1:3], ["rm", "-f"])
            self.assertEqual(calls[-1][1:3], ["volume", "rm"])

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
                        "id": 9, "tag_name": payload["tag_name"], "draft": False, "prerelease": False,
                        "body": payload["body"], "upload_url": "https://uploads.github.com/x/assets{?name,label}",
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

    def test_remote_disconnect_after_acceptance_recovers_by_asset_readback(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "evidence"
            root.mkdir()
            prereg_sha = self.make_evidence(root)
            state = {"release": None, "data": {}, "uploads": 0, "disconnected": False}
            def fake_request(method, url, token, payload=None, content_type="application/vnd.github+json"):
                if method == "GET" and "/releases/tags/" in url:
                    if state["release"] is None:
                        raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
                    return json.dumps(state["release"]).encode(), {}
                if method == "POST" and url.endswith("/releases"):
                    state["release"] = {
                        "id": 19, "tag_name": payload["tag_name"], "draft": False, "prerelease": False,
                        "body": payload["body"], "upload_url": "https://uploads.github.com/x/assets{?name,label}",
                        "html_url": "https://github.com/x/release", "assets": [],
                    }
                    return json.dumps(state["release"]).encode(), {}
                if method == "GET" and url.endswith("/releases/19"):
                    return json.dumps(state["release"]).encode(), {}
                if method == "POST" and "uploads.github.com" in url:
                    state["uploads"] += 1
                    asset_id = 19 + state["uploads"]
                    name = url.split("name=", 1)[1]
                    state["data"][asset_id] = payload
                    asset = {
                        "id": asset_id, "name": name, "state": "uploaded",
                        "size": len(payload), "browser_download_url": "https://github.com/x/asset/" + str(asset_id),
                    }
                    state["release"]["assets"].append(asset)
                    if not state["disconnected"]:
                        state["disconnected"] = True
                        raise MODULE.http.client.RemoteDisconnected("response lost after server accepted upload")
                    return json.dumps(asset).encode(), {}
                if method == "GET" and "/releases/assets/" in url:
                    return state["data"][int(url.rsplit("/", 1)[1])], {}
                if method == "PATCH" and url.endswith("/releases/19"):
                    state["release"]["body"] = payload["body"]
                    return json.dumps(state["release"]).encode(), {}
                raise AssertionError((method, url))
            with patch.dict(os.environ, {"GH_TOKEN": "test-token"}), patch.object(MODULE, "request", side_effect=fake_request):
                receipt = MODULE.publish(root, SOURCE, IMAGE, prereg_sha, "failed", "candidate_failed")
            self.assertEqual(receipt["status"], "verified")
            self.assertEqual(state["uploads"], 2)
            self.assertEqual(len(state["release"]["assets"]), 2)
            archive_asset = state["release"]["assets"][0]
            self.assertEqual(hashlib.sha256(state["data"][archive_asset["id"]]).hexdigest(), receipt["asset_sha256"])

    def test_remote_disconnect_before_acceptance_retries_after_release_refresh(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "evidence"
            root.mkdir()
            prereg_sha = self.make_evidence(root)
            state = {"release": None, "data": {}, "uploads": 0, "disconnected": False}
            def fake_request(method, url, token, payload=None, content_type="application/vnd.github+json"):
                if method == "GET" and "/releases/tags/" in url:
                    if state["release"] is None:
                        raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
                    return json.dumps(state["release"]).encode(), {}
                if method == "POST" and url.endswith("/releases"):
                    state["release"] = {
                        "id": 29, "tag_name": payload["tag_name"], "draft": False, "prerelease": False,
                        "body": payload["body"], "upload_url": "https://uploads.github.com/x/assets{?name,label}",
                        "html_url": "https://github.com/x/release", "assets": [],
                    }
                    return json.dumps(state["release"]).encode(), {}
                if method == "GET" and url.endswith("/releases/29"):
                    return json.dumps(state["release"]).encode(), {}
                if method == "POST" and "uploads.github.com" in url:
                    state["uploads"] += 1
                    if not state["disconnected"]:
                        state["disconnected"] = True
                        raise MODULE.http.client.RemoteDisconnected("connection lost before asset acceptance")
                    asset_id = 29 + state["uploads"]
                    name = url.split("name=", 1)[1]
                    state["data"][asset_id] = payload
                    asset = {
                        "id": asset_id, "name": name, "state": "uploaded",
                        "size": len(payload), "browser_download_url": "https://github.com/x/asset/" + str(asset_id),
                    }
                    state["release"]["assets"].append(asset)
                    return json.dumps(asset).encode(), {}
                if method == "GET" and "/releases/assets/" in url:
                    return state["data"][int(url.rsplit("/", 1)[1])], {}
                if method == "PATCH" and url.endswith("/releases/29"):
                    state["release"]["body"] = payload["body"]
                    return json.dumps(state["release"]).encode(), {}
                raise AssertionError((method, url))
            with patch.dict(os.environ, {"GH_TOKEN": "test-token"}), patch.object(MODULE, "request", side_effect=fake_request), patch.object(MODULE.time, "sleep"):
                receipt = MODULE.publish(root, SOURCE, IMAGE, prereg_sha, "failed", "candidate_failed")
            self.assertEqual(receipt["status"], "verified")
            self.assertEqual(state["uploads"], 3)
            self.assertEqual(len(state["release"]["assets"]), 2)

    def test_readback_mismatch_fails_closed(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "evidence"
            root.mkdir()
            prereg_sha = self.make_evidence(root)
            def fake_request(method, url, token, payload=None, content_type="application/vnd.github+json"):
                if method == "GET" and "/releases/tags/" in url:
                    raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
                if method == "POST" and url.endswith("/releases"):
                    return json.dumps({"tag_name": payload["tag_name"], "draft": False, "prerelease": False, "body": payload["body"], "upload_url": "https://uploads.github.com/x/assets{?name,label}", "html_url": "https://github.com/x/release", "assets": []}).encode(), {}
                if method == "POST" and "uploads.github.com" in url:
                    return json.dumps({"id": 7, "name": url.split("name=", 1)[1], "state": "uploaded", "size": len(payload), "browser_download_url": "https://github.com/x/asset"}).encode(), {}
                if method == "GET":
                    return b"tampered", {}
                raise AssertionError((method, url))
            with patch.dict(os.environ, {"GH_TOKEN": "test-token"}), patch.object(MODULE, "request", side_effect=fake_request):
                with self.assertRaisesRegex(RuntimeError, "read-back"):
                    MODULE.publish(root, SOURCE, IMAGE, prereg_sha, "failed", "candidate_failed")



    def test_global_preregistration_claim_is_idempotent_only_for_same_attempt(self):
        with tempfile.TemporaryDirectory() as temp:
            prereg_path = Path(temp) / "preregistration.json"
            prereg_path.write_bytes(MODULE.canonical_json(PREREG))
            prereg_sha = MODULE.sha256_file(prereg_path)
            state = {"release": None, "data": {}, "next_id": 41}

            def fake_request(method, url, token, payload=None, content_type="application/vnd.github+json"):
                if method == "GET" and "/releases/tags/" in url:
                    if state["release"] is None:
                        raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
                    return json.dumps(state["release"]).encode(), {}
                if method == "POST" and url.endswith("/releases"):
                    state["release"] = {
                        "id": 41, "tag_name": payload["tag_name"], "body": payload["body"],
                        "upload_url": "https://uploads.github.com/x/assets{?name,label}",
                        "html_url": "https://github.com/mojtaba-arvin/agent-native/releases/tag/" + payload["tag_name"],
                        "draft": False, "prerelease": False, "assets": [],
                    }
                    return json.dumps(state["release"]).encode(), {}
                if method == "POST" and "uploads.github.com" in url:
                    asset_id = state["next_id"]
                    state["next_id"] += 1
                    state["data"][asset_id] = payload
                    asset = {
                        "id": asset_id,
                        "name": MODULE.urllib.parse.unquote(url.split("name=", 1)[1]),
                        "state": "uploaded",
                        "size": len(payload),
                        "browser_download_url": "https://github.com/mojtaba-arvin/agent-native/assets/" + str(asset_id),
                    }
                    state["release"]["assets"].append(asset)
                    return json.dumps(asset).encode(), {}
                if method == "GET" and "/releases/assets/" in url:
                    return state["data"][int(url.rsplit("/", 1)[1])], {}
                if method == "PATCH" and url.endswith("/releases/41"):
                    state["release"]["body"] = payload["body"]
                    return json.dumps(state["release"]).encode(), {}
                raise AssertionError((method, url))

            with patch.dict(os.environ, {"GH_TOKEN": "test-token"}), patch.object(MODULE, "request", side_effect=fake_request):
                first = MODULE.claim_preregistration(prereg_path, SOURCE, IMAGE, prereg_sha, RUN_ID)
                second = MODULE.claim_preregistration(prereg_path, SOURCE, IMAGE, prereg_sha, RUN_ID)
                self.assertEqual(first["status"], "claimed")
                self.assertTrue(first["readback_verified"])
                self.assertEqual(first["asset_sha256"], second["asset_sha256"])
                self.assertEqual(len(state["release"]["assets"]), 1)
                with self.assertRaisesRegex(RuntimeError, "preregistration_already_consumed"):
                    MODULE.claim_preregistration(
                        prereg_path, SOURCE, IMAGE, prereg_sha, "20261215T120001Z-abcdef123456"
                    )

    def test_global_preregistration_claim_rejects_asset_readback_mismatch(self):
        with tempfile.TemporaryDirectory() as temp:
            prereg_path = Path(temp) / "preregistration.json"
            prereg_path.write_bytes(MODULE.canonical_json(PREREG))
            prereg_sha = MODULE.sha256_file(prereg_path)
            state = {"release": None, "data": {}, "next_id": 51}

            def fake_request(method, url, token, payload=None, content_type="application/vnd.github+json"):
                if method == "GET" and "/releases/tags/" in url:
                    if state["release"] is None:
                        raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
                    return json.dumps(state["release"]).encode(), {}
                if method == "POST" and url.endswith("/releases"):
                    state["release"] = {
                        "id": 51, "tag_name": payload["tag_name"], "body": payload["body"],
                        "upload_url": "https://uploads.github.com/x/assets{?name,label}",
                        "html_url": "https://github.com/mojtaba-arvin/agent-native/releases/tag/" + payload["tag_name"],
                        "draft": False, "prerelease": False, "assets": [],
                    }
                    return json.dumps(state["release"]).encode(), {}
                if method == "POST" and "uploads.github.com" in url:
                    asset_id = state["next_id"]
                    state["next_id"] += 1
                    asset = {"id": asset_id, "name": "t02-cohort-claim.json", "state": "uploaded", "size": len(payload)}
                    state["release"]["assets"].append(asset)
                    state["data"][asset_id] = payload
                    return json.dumps(asset).encode(), {}
                if method == "GET" and "/releases/assets/" in url:
                    return b"tampered", {}
                raise AssertionError((method, url))

            with patch.dict(os.environ, {"GH_TOKEN": "test-token"}), patch.object(MODULE, "request", side_effect=fake_request):
                with self.assertRaisesRegex(RuntimeError, "read-back size/SHA-256 verification failed"):
                    MODULE.claim_preregistration(prereg_path, SOURCE, IMAGE, prereg_sha, RUN_ID)

    def test_gateway_precreated_measured_release_is_reused_without_release_create(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "evidence"
            root.mkdir()
            prereg_sha = self.make_evidence(root)
            tag = "t02-ci-123456789-1-measured"
            uploaded = {}
            gateway_body = (
                "gateway-evidence-release:v1\n"
                "t02-gateway-precreated:v1\n"
                "role:measured\n"
                f"tag_name:{tag}\n"
                f"source_sha:{SOURCE}\n"
                "workflow_path:.github/workflows/t02-image.yml\n"
                "workflow_run_id:123456789\n"
                "workflow_run_attempt:1\n"
            )
            release = {
                "id": 92,
                "tag_name": tag,
                "draft": False,
                "prerelease": False,
                "body": gateway_body,
                "upload_url": "https://uploads.github.com/x/assets{?name,label}",
                "html_url": "https://github.com/x/release",
                "assets": [],
            }
            release_posts = []

            def fake_request(method, url, token, payload=None, content_type="application/vnd.github+json"):
                if method == "GET" and "/releases/tags/" in url:
                    return json.dumps(release).encode(), {}
                if method == "POST" and url.endswith("/releases"):
                    release_posts.append(payload)
                    raise AssertionError("Gateway-precreated Release must be reused")
                if method == "POST" and "uploads.github.com" in url:
                    asset_id = 200 + len(uploaded)
                    name = MODULE.urllib.parse.unquote(url.split("name=", 1)[1])
                    uploaded[asset_id] = payload
                    asset = {
                        "id": asset_id, "name": name, "state": "uploaded", "size": len(payload),
                        "browser_download_url": "https://github.com/x/asset/" + str(asset_id),
                    }
                    release["assets"].append(asset)
                    return json.dumps(asset).encode(), {}
                if method == "GET" and "/releases/assets/" in url:
                    return uploaded[int(url.rsplit("/", 1)[1])], {}
                if method == "PATCH" and url.endswith("/releases/92"):
                    release["body"] = payload["body"]
                    return json.dumps(release).encode(), {}
                if method == "GET" and url.endswith("/releases/92"):
                    return json.dumps(release).encode(), {}
                raise AssertionError((method, url))

            with patch.dict(os.environ, {
                "GH_TOKEN": "test-token",
                "T02_REQUIRE_GATEWAY_PRECREATED": "1",
                "T02_MEASURED_RELEASE_TAG": tag,
                "GITHUB_RUN_ID": "987654321",
                "GITHUB_RUN_ATTEMPT": "2",
            }), patch.object(MODULE, "request", side_effect=fake_request):
                receipt = MODULE.publish(root, SOURCE, IMAGE, prereg_sha, "failed", "candidate_failed")

            self.assertEqual(receipt["status"], "verified")
            self.assertEqual(release_posts, [])
            self.assertEqual(len(release["assets"]), 2)
            self.assertEqual(release["body"].split("\n\n", 1)[0], gateway_body.rstrip())
            self.assertEqual(release["body"].count("gateway-evidence-release:v1"), 1)
            self.assertIn("Public, sanitized T02 measured-run attempt evidence.", release["body"])
            self.assertIn("workflow_run_attempt:1", release["body"].splitlines())


    def test_gateway_precreated_measured_release_rejects_mismatched_run_binding(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "evidence"
            root.mkdir()
            prereg_sha = self.make_evidence(root)
            tag = "t02-ci-123456789-1-measured"
            release = {
                "id": 94, "tag_name": tag, "draft": False, "prerelease": False,
                "body": (
                    "gateway-evidence-release:v1\n"
                    "t02-gateway-precreated:v1\n"
                    "role:measured\n"
                    f"tag_name:{tag}\nsource_sha:{SOURCE}\n"
                    "workflow_path:.github/workflows/t02-image.yml\n"
                    "workflow_run_id:987654321\n"
                    "workflow_run_attempt:2\n"
                ),
            }

            def fake_request(method, url, token, payload=None, content_type="application/vnd.github+json"):
                if method == "GET" and "/releases/tags/" in url:
                    return json.dumps(release).encode(), {}
                self.fail("publisher must reject incomplete Gateway binding before upload")

            with patch.dict(os.environ, {
                "GH_TOKEN": "test-token",
                "T02_REQUIRE_GATEWAY_PRECREATED": "1",
                "T02_MEASURED_RELEASE_TAG": tag,
                "GITHUB_RUN_ID": "123456789",
                "GITHUB_RUN_ATTEMPT": "1",
            }), patch.object(MODULE, "request", side_effect=fake_request):
                with self.assertRaisesRegex(RuntimeError, "exact Gateway run binding"):
                    MODULE.publish(root, SOURCE, IMAGE, prereg_sha, "failed", "candidate_failed")


    def test_gateway_precreated_measured_release_rejects_noncanonical_tag(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "evidence"
            root.mkdir()
            prereg_sha = self.make_evidence(root)
            tag = "t02-ci-123456789-measured"
            release = {
                "id": 96, "tag_name": tag, "draft": False, "prerelease": False,
                "body": "gateway-evidence-release:v1",
            }

            def fake_request(method, url, token, payload=None, content_type="application/vnd.github+json"):
                if method == "GET" and "/releases/tags/" in url:
                    return json.dumps(release).encode(), {}
                self.fail("publisher must reject noncanonical Gateway tag before upload")

            with patch.dict(os.environ, {
                "GH_TOKEN": "test-token",
                "T02_REQUIRE_GATEWAY_PRECREATED": "1",
                "T02_MEASURED_RELEASE_TAG": tag,
                "GITHUB_RUN_ID": "987654321",
                "GITHUB_RUN_ATTEMPT": "2",
            }), patch.object(MODULE, "request", side_effect=fake_request):
                with self.assertRaisesRegex(RuntimeError, "tag does not identify an exact Gateway run"):
                    MODULE.publish(root, SOURCE, IMAGE, prereg_sha, "failed", "candidate_failed")

    def test_gateway_precreated_claim_release_is_waited_for_and_reused(self):
        with tempfile.TemporaryDirectory() as temp:
            prereg_path = Path(temp) / "preregistration.json"
            prereg_path.write_bytes(MODULE.canonical_json(PREREG))
            prereg_sha = MODULE.sha256_file(prereg_path)
            claim = {
                "schema_version": 1,
                "status": "claimed",
                "cohort_run_id": RUN_ID,
                "source_sha": SOURCE,
                "image_ref": IMAGE,
                "preregistration_sha256": prereg_sha,
                "capacity_evidence_authorized": False,
                "selection_authorized": False,
                "decision": "not_selected",
            }
            claim_bytes = MODULE.canonical_json(claim)
            tag = "t02-cohort-claim-" + prereg_sha
            body = (
                "Global one-time T02 cohort preregistration claim.\n\n"
                "t02-cohort-claim:v1\n" + claim_bytes.decode("utf-8")
            )
            release = {
                "id": 93,
                "tag_name": tag,
                "draft": False,
                "prerelease": False,
                "body": body,
                "upload_url": "https://uploads.github.com/x/assets{?name,label}",
                "html_url": "https://github.com/x/release",
                "assets": [],
            }
            state = {"lookups": 0, "release_posts": 0, "data": {}}

            def fake_request(method, url, token, payload=None, content_type="application/vnd.github+json"):
                if method == "GET" and "/releases/tags/" in url:
                    state["lookups"] += 1
                    if state["lookups"] == 1:
                        raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
                    return json.dumps(release).encode(), {}
                if method == "POST" and url.endswith("/releases"):
                    state["release_posts"] += 1
                    raise AssertionError("Gateway must precreate the one-time claim Release")
                if method == "POST" and "uploads.github.com" in url:
                    asset_id = 301
                    name = MODULE.urllib.parse.unquote(url.split("name=", 1)[1])
                    state["data"][asset_id] = payload
                    asset = {
                        "id": asset_id, "name": name, "state": "uploaded", "size": len(payload),
                        "browser_download_url": "https://github.com/x/asset/" + str(asset_id),
                    }
                    release["assets"].append(asset)
                    return json.dumps(asset).encode(), {}
                if method == "GET" and "/releases/assets/" in url:
                    return state["data"][int(url.rsplit("/", 1)[1])], {}
                if method == "PATCH" and url.endswith("/releases/93"):
                    release["body"] = payload["body"]
                    return json.dumps(release).encode(), {}
                raise AssertionError((method, url))

            stdout = io.StringIO()
            stderr = io.StringIO()
            with patch.dict(os.environ, {
                "GH_TOKEN": "test-token",
                "T02_REQUIRE_GATEWAY_PRECREATED": "1",
            }), patch.object(MODULE, "request", side_effect=fake_request), patch.object(MODULE.time, "sleep"), contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                receipt = MODULE.claim_preregistration(prereg_path, SOURCE, IMAGE, prereg_sha, RUN_ID)

            self.assertIn("GATEWAY_CLAIM_REQUIRED:v1", stderr.getvalue())
            self.assertNotIn("GATEWAY_CLAIM_REQUIRED:v1", stdout.getvalue())
            self.assertEqual(receipt["status"], "claimed")
            self.assertTrue(receipt["readback_verified"])
            self.assertEqual(state["lookups"], 2)
            self.assertEqual(state["release_posts"], 0)
            self.assertEqual(len(release["assets"]), 1)



class RuntimeCleanupTests(unittest.TestCase):
    def make_state(self, parent):
        root = Path(parent) / RUN_ID
        (root / "host-probe/loadgen-calibration").mkdir(parents=True)
        (root / "cohort-claim").mkdir(mode=0o700)
        resources = {
            "PG_RUST": "t02-pg-rust-20261215T120000Z-abcdef123456",
            "PG_GO": "t02-pg-go-20261215T120000Z-abcdef123456",
            "VOL_RUST": "t02-pg-rust-20261215T120000Z-abcdef123456",
            "VOL_GO": "t02-pg-go-20261215T120000Z-abcdef123456",
        }
        fingerprint = (
            f"image_ref={IMAGE}\nsource_sha={'c' * 40}\n"
            f"postgres_rust_container={resources['PG_RUST']}\npostgres_go_container={resources['PG_GO']}\n"
            f"postgres_rust_volume={resources['VOL_RUST']}\npostgres_go_volume={resources['VOL_GO']}\n"
        ).encode()
        (root / "host-fingerprint.txt").write_bytes(fingerprint)
        fingerprint_sha = MODULE.hashlib.sha256(fingerprint).hexdigest()
        calibration_bytes = json.dumps({"status": "pass"}).encode()
        (root / "host-probe/loadgen-calibration/calibration.json").write_bytes(calibration_bytes)
        probe = {
            "status": "pass", "image_ref": IMAGE, "source_sha": "c" * 40,
            "host_fingerprint_sha256": fingerprint_sha, "token_hmac_key_sha256": "e" * 64,
            "candidate_benchmark_dispatched": False, "preregistration_frozen": False,
            "candidate_source_shas": {"rust": "1" * 40, "go": "2" * 40},
            "postgres": {"distinct_clusters": True, "equivalent_build_and_settings": True},
        }
        probe_bytes = json.dumps(probe).encode()
        (root / "host-probe/host-probe.json").write_bytes(probe_bytes)
        (root / "host-fingerprint.sha256").write_text(fingerprint_sha + "  host-fingerprint.txt" + chr(10))
        storage_profile = b"protected"
        (root / "postgres-storage-profile.txt").write_bytes(storage_profile)
        (root / "image-source.json").write_text(json.dumps({"source_sha": "c" * 40, "platform": "linux/amd64"}))
        (root / "image-lock.json").write_text(json.dumps({"source_sha": "c" * 40, "image_ref": IMAGE, "platform": "linux/amd64", "provenance": "GitHub artifact attestation", "sbom_sha256": "f" * 64}))
        prereg = {
            "status": "frozen", "image_ref": IMAGE, "source_sha": "c" * 40,
            "host_probe_sha256": MODULE.hashlib.sha256(probe_bytes).hexdigest(),
            "host_fingerprint_sha256": fingerprint_sha, "token_hmac_key_sha256": "e" * 64,
            "candidate_source_shas": {"rust": "1" * 40, "go": "2" * 40},
            "postgres_storage_profile_sha256": MODULE.hashlib.sha256(storage_profile).hexdigest(),
            "load_generator_calibration_sha256": MODULE.hashlib.sha256(calibration_bytes).hexdigest(),
        }
        prereg_bytes = json.dumps(prereg).encode()
        (root / "preregistration.json").write_bytes(prereg_bytes)
        prereg_sha = MODULE.hashlib.sha256(prereg_bytes).hexdigest()
        (root / "preregistration.sha256").write_text(prereg_sha + "  preregistration.json" + chr(10))
        claim = {
            "schema_version": 1, "status": "running", "cohort_run_id": RUN_ID,
            "source_sha": "c" * 40, "image_ref": IMAGE, "preregistration_sha256": prereg_sha,
            "global_claim_release_url": f"https://github.com/{MODULE.REPO}/releases/tag/t02-cohort-claim-{prereg_sha}",
            "global_claim_asset_sha256": "d" * 64, "global_claim_readback_verified": True,
        }
        (root / "cohort-claim/claim.json").write_text(json.dumps(claim), encoding="utf-8")
        (root / "postgres-containers.env").write_text("".join(f"{key}={value}" + chr(10) for key, value in resources.items()))
        files = MODULE.HOST_STATE_FILES - {
            "host-probe/host-probe.json", "host-probe/loadgen-calibration/calibration.json",
            "preregistration.json", "preregistration.sha256", "host-fingerprint.txt",
            "host-fingerprint.sha256", "postgres-containers.env", "image-source.json", "image-lock.json",
            "postgres-storage-profile.txt", "cohort-claim/claim.json",
        }
        for name in files:
            (root / name).write_text("protected", encoding="utf-8")
        (root / "pg-credentials.env").write_text("export T02_RUST_DSN=secret\\n")
        for path in root.rglob("*"):
            if path.is_file():
                path.chmod(0o600)
        (root / "host-probe").chmod(0o700)
        (root / "host-probe/loadgen-calibration").chmod(0o700)
        (root / "cohort-claim").chmod(0o700)
        root.chmod(0o700)
        return root, resources

    def make_complete_cohort(self, parent, runtime_root, controlled_host=None):
        evidence = Path(parent) / "complete-cohort"
        evidence.mkdir()
        ci_rehearsal = os.environ.get("T02_CI_REHEARSAL") == "1"
        test_mode = os.environ.get("T02_TEST_MODE") == "1"
        if controlled_host is None:
            controlled_host = not (ci_rehearsal or test_mode)
        measurement_class = (
            "ci_rehearsal_non_capacity" if ci_rehearsal
            else "test_mock_non_capacity" if test_mode or not controlled_host
            else "controlled_host_candidate_measurement"
        )
        prereg = json.loads((runtime_root / "preregistration.json").read_text(encoding="utf-8"))
        pairs = []
        for index in range(1, 11):
            pair_id = f"pair-{index:02d}"
            order = ["rust", "go"] if index % 2 else ["go", "rust"]
            runs = {}
            for candidate in ("rust", "go"):
                run_dir = evidence / pair_id / candidate
                run_dir.mkdir(parents=True)
                manifest = {"status": "pass", "pair_id": pair_id, "candidate": candidate}
                cgroup = {"status": "pass", "cpu_seconds_per_5000": 5.0}
                pg_cgroup = {"status": "pass", "cpu_seconds": 4.0}
                manifest_path = run_dir / "run_manifest.json"
                candidate_path = run_dir / "candidate_cgroup.json"
                postgres_path = run_dir / "postgres_cgroup.json"
                manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
                candidate_path.write_text(json.dumps(cgroup), encoding="utf-8")
                postgres_path.write_text(json.dumps(pg_cgroup), encoding="utf-8")
                runs[candidate] = {
                    "run_manifest_sha256": MODULE.sha256_file(manifest_path),
                    "raw_trace_sha256": "a" * 64,
                    "candidate_cgroup_sha256": MODULE.sha256_file(candidate_path),
                    "postgres_cgroup_sha256": MODULE.sha256_file(postgres_path),
                }
            pairs.append({
                "pair_id": pair_id,
                "seed": f"unique-t02-seed-{index}",
                "candidate_order": order,
                "runs": runs,
            })
        cohort = {
            "schema_version": 1,
            "status": "collected",
            "controlled_host": controlled_host,
            "measurement_class": measurement_class,
            "source_sha": prereg["source_sha"],
            "image_ref": IMAGE,
            "preregistration_sha256": MODULE.sha256_file(runtime_root / "preregistration.json"),
            "pair_count": 10,
            "candidate_run_count": 20,
            "capacity_evidence_authorized": False,
            "selection_authorized": False,
            "runtime_selection_authorized": False,
            "pairs": pairs,
        }
        manifest_path = evidence / "cohort_manifest.json"
        manifest_path.write_text(json.dumps(cohort, sort_keys=True), encoding="utf-8")
        (evidence / "cohort_manifest.sha256").write_text(
            MODULE.sha256_file(manifest_path) + "  cohort_manifest.json\n", encoding="ascii"
        )
        return evidence

    def fake_docker(self, resources, wrong_image=False, wrong_volume=False):
        calls = []
        def run(args, **kwargs):
            calls.append(args)
            if args[1] == "inspect":
                container = args[-1]
                if args[2] == "--format":
                    template = args[3]
                    if template == "{{.Config.Image}}":
                        value = "ghcr.io/wrong/image@sha256:" + "b" * 64 if wrong_image else IMAGE
                    else:
                        value = "wrong-volume" if wrong_volume and container == resources["PG_RUST"] else resources["VOL_RUST"] if container == resources["PG_RUST"] else resources["VOL_GO"]
                    return subprocess.CompletedProcess(args, 0, value + "\n", "")
            return subprocess.CompletedProcess(args, 0, "", "")
        return calls, run

    def test_ci_rehearsal_cleanup_accepts_only_explicit_noncapacity_cohort(self):
        with tempfile.TemporaryDirectory() as temp:
            root, resources = self.make_state(temp)
            calls, fake_run = self.fake_docker(resources)
            with patch.dict(os.environ, {"T02_CI_REHEARSAL": "1"}):
                cohort_evidence = self.make_complete_cohort(temp, root, controlled_host=False)
                with patch.object(MODULE.subprocess, "run", side_effect=fake_run):
                    MODULE.cleanup_host_state(root, root / "preregistration.json", root, IMAGE, cohort_evidence)
            self.assertFalse(root.exists())
            self.assertEqual(calls[-2], ["docker", "rm", "-f", resources["PG_RUST"], resources["PG_GO"]])
            self.assertEqual(calls[-1], ["docker", "volume", "rm", resources["VOL_RUST"], resources["VOL_GO"]])

    def test_noncapacity_cohort_cannot_be_cleaned_as_a_real_host_run(self):
        with tempfile.TemporaryDirectory() as temp:
            root, resources = self.make_state(temp)
            cohort_evidence = self.make_complete_cohort(temp, root, controlled_host=False)
            calls, fake_run = self.fake_docker(resources)
            with patch.dict(os.environ, {}, clear=True), patch.object(MODULE.subprocess, "run", side_effect=fake_run):
                with self.assertRaisesRegex(ValueError, "controlled_host_classification_mismatch"):
                    MODULE.cleanup_host_state(root, root / "preregistration.json", root, IMAGE, cohort_evidence)
            self.assertTrue(root.exists())
            self.assertFalse(any(call[:3] == ["docker", "rm", "-f"] for call in calls))

    def test_verified_cleanup_removes_exact_state_and_only_owned_resources(self):
        with tempfile.TemporaryDirectory() as temp:
            root, resources = self.make_state(temp)
            cohort_evidence = self.make_complete_cohort(temp, root)
            source_manifest = json.loads((root / "image-source.json").read_text(encoding="utf-8"))
            image_lock = json.loads((root / "image-lock.json").read_text(encoding="utf-8"))
            self.assertNotIn("image_ref", source_manifest)
            self.assertEqual(source_manifest["source_sha"], "c" * 40)
            self.assertEqual(image_lock["image_ref"], IMAGE)
            calls, fake_run = self.fake_docker(resources)
            with patch.object(MODULE.subprocess, "run", side_effect=fake_run):
                MODULE.cleanup_host_state(root, root / "preregistration.json", root, IMAGE, cohort_evidence)
            self.assertFalse(root.exists())
            self.assertEqual(calls[-2], ["docker", "rm", "-f", resources["PG_RUST"], resources["PG_GO"]])
            self.assertEqual(calls[-1], ["docker", "volume", "rm", resources["VOL_RUST"], resources["VOL_GO"]])

    def test_image_mismatch_preserves_state_and_removes_nothing(self):
        with tempfile.TemporaryDirectory() as temp:
            root, resources = self.make_state(temp)
            cohort_evidence = self.make_complete_cohort(temp, root)
            calls, fake_run = self.fake_docker(resources, wrong_image=True)
            with patch.object(MODULE.subprocess, "run", side_effect=fake_run):
                with self.assertRaisesRegex(ValueError, "image_mismatch"):
                    MODULE.cleanup_host_state(root, root / "preregistration.json", root, IMAGE, cohort_evidence)
            self.assertTrue(root.exists())
            self.assertFalse(any(call[:3] == ["docker", "rm", "-f"] for call in calls))

    def test_image_lock_digest_mismatch_preserves_state_and_removes_nothing(self):
        with tempfile.TemporaryDirectory() as temp:
            root, resources = self.make_state(temp)
            cohort_evidence = self.make_complete_cohort(temp, root)
            lock_path = root / "image-lock.json"
            lock = json.loads(lock_path.read_text(encoding="utf-8"))
            lock["image_ref"] = "ghcr.io/mojtaba-arvin/agent-native-t02@sha256:" + "b" * 64
            lock_path.write_text(json.dumps(lock), encoding="utf-8")
            lock_path.chmod(0o600)
            calls, fake_run = self.fake_docker(resources)
            with patch.object(MODULE.subprocess, "run", side_effect=fake_run):
                with self.assertRaisesRegex(ValueError, "image_lock_identity_mismatch"):
                    MODULE.cleanup_host_state(root, root / "preregistration.json", root, IMAGE, cohort_evidence)
            self.assertTrue(root.exists())
            self.assertFalse(any(call[:3] == ["docker", "rm", "-f"] for call in calls))

    def test_unexpected_file_fails_closed(self):
        with tempfile.TemporaryDirectory() as temp:
            root, resources = self.make_state(temp)
            cohort_evidence = self.make_complete_cohort(temp, root)
            (root / "operator-file.txt").write_text("retain")
            with self.assertRaisesRegex(ValueError, "allow_list_mismatch"):
                MODULE.cleanup_host_state(root, root / "preregistration.json", root, IMAGE, cohort_evidence)
            self.assertTrue(root.exists())


    def test_incomplete_cohort_manifest_prevents_destructive_cleanup(self):
        with tempfile.TemporaryDirectory() as temp:
            root, resources = self.make_state(temp)
            evidence = Path(temp) / "incomplete-cohort"
            evidence.mkdir()
            ci_rehearsal = os.environ.get("T02_CI_REHEARSAL") == "1"
            test_mode = os.environ.get("T02_TEST_MODE") == "1"
            controlled_host = not (ci_rehearsal or test_mode)
            measurement_class = (
                "ci_rehearsal_non_capacity" if ci_rehearsal
                else "test_mock_non_capacity" if test_mode
                else "controlled_host_candidate_measurement"
            )
            (evidence / "cohort_manifest.json").write_text(json.dumps({
                "schema_version": 1, "status": "collected", "controlled_host": controlled_host,
                "measurement_class": measurement_class,
                "source_sha": "c" * 40, "image_ref": IMAGE,
                "preregistration_sha256": MODULE.sha256_file(root / "preregistration.json"),
                "pair_count": 9, "candidate_run_count": 18, "runtime_selection_authorized": False, "pairs": [],
            }), encoding="utf-8")
            manifest = evidence / "cohort_manifest.json"
            (evidence / "cohort_manifest.sha256").write_text(
                MODULE.sha256_file(manifest) + "  cohort_manifest.json\n", encoding="ascii"
            )
            calls, fake_run = self.fake_docker(resources)
            with patch.object(MODULE.subprocess, "run", side_effect=fake_run):
                with self.assertRaisesRegex(ValueError, "pair_or_run_count_mismatch"):
                    MODULE.cleanup_host_state(root, root / "preregistration.json", root, IMAGE, evidence)
            self.assertTrue(root.exists())
            self.assertFalse(any(call[:3] == ["docker", "rm", "-f"] for call in calls))


    def test_exact_precreated_release_tag_override_is_validated(self):
        with patch.dict(os.environ, {"T02_MEASURED_RELEASE_TAG": "t02-ci-probe-20261228-measured"}):
            self.assertEqual(
                MODULE.resolve_release_tag(
                    "T02_MEASURED_RELEASE_TAG",
                    "T02_MEASURED_RELEASE_TAG_PREFIX",
                    "t02-measured",
                    "run-1",
                    "measured",
                ),
                "t02-ci-probe-20261228-measured",
            )
        with patch.dict(os.environ, {"T02_MEASURED_RELEASE_TAG": "t02-ci/probe"}):
            with self.assertRaisesRegex(ValueError, "invalid T02 measured Release tag"):
                MODULE.resolve_release_tag(
                    "T02_MEASURED_RELEASE_TAG",
                    "T02_MEASURED_RELEASE_TAG_PREFIX",
                    "t02-measured",
                    "run-1",
                    "measured",
                )


if __name__ == "__main__":
    unittest.main()
