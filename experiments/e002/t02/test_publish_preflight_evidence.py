import hashlib
import json
import os
import sys
import tempfile
import tarfile
import unittest
from unittest.mock import patch
from pathlib import Path

import importlib.util
MODULE_PATH = Path(__file__).parent / "publish-preflight-evidence.py"
SPEC = importlib.util.spec_from_file_location("publish_preflight_evidence", MODULE_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)
ALLOWED, safe_bundle = MODULE.ALLOWED, MODULE.safe_bundle


SOURCE = "c29572fc6e9588feed6fb6085d39a548a88e5938"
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




class EvidencePublisherTests(unittest.TestCase):
    def make_bundle(self, root):
        (root / "host-probe").mkdir()
        (root / "image-source.json").write_text(json.dumps({
            "source_sha": SOURCE, "image_ref": IMAGE, "platform": "linux/amd64"
        }))
        (root / "image-lock.json").write_text(json.dumps({
            "source_sha": SOURCE, "image_ref": IMAGE, "platform": "linux/amd64",
            "build_run_id": "123456", "sbom_sha256": "c" * 64,
            "provenance": "GitHub artifact attestation"
        }))
        (root / "host-probe" / "host-probe.json").write_text(json.dumps({
            "schema_version": 1, "source_sha": SOURCE, "image_ref": IMAGE,
            "host_fingerprint_sha256": "d" * 64, "token_hmac_key_sha256": "b" * 64, "status": "pass",
            "postgres": {"rust": {"system_identifier": "123456", "server_addr": "10.1.2.3",
                "server_port": 5433, "database": "agent_native", "postmaster_start_time": "private",
                "version": "PostgreSQL 16", "settings": {"fsync": "on", "data_directory": "/var/lib/postgresql/16/main", "unix_socket_directories": "/var/run/postgresql"}}}
        }))
        prereg = root / "preregistration.json"
        prereg.write_text(json.dumps({
            "schema_version": 1, "status": "frozen", "source_sha": SOURCE,
            "image_ref": IMAGE, "host_probe_sha256": "e" * 64,
            "host_fingerprint_sha256": "d" * 64, "token_hmac_key_sha256": "b" * 64,
            "postgres_by_candidate": {"rust": {"system_identifier": "123456", "server_addr": "10.1.2.3",
                "server_port": 5433, "database": "agent_native", "postmaster_start_time": "private",
                "version": "PostgreSQL 16", "settings": {"fsync": "on", "data_directory": "/var/lib/postgresql/16/main", "unix_socket_directories": "/var/run/postgresql"}}},
            "selection_authorized": False
        }))
        sha = hashlib.sha256(prereg.read_bytes()).hexdigest()
        (root / "preregistration.sha256").write_text(sha + "  preregistration.json\n")
        return sha

    def test_exact_allowlist_builds_manifested_archive(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "evidence"
            root.mkdir()
            prereg_sha = self.make_bundle(root)
            archive = Path(temp) / "bundle.tar.gz"
            manifest = safe_bundle(root, SOURCE, IMAGE, prereg_sha, "run-1", archive)
            self.assertEqual(set(manifest["files"]), ALLOWED)
            self.assertTrue(archive.is_file())
            with tarfile.open(archive, "r:gz") as tar:
                names = {member.name: member for member in tar.getmembers()}
                public_probe = tar.extractfile(names["T02/run-1/host-probe/host-probe.json"]).read()
                public_prereg = tar.extractfile(names["T02/run-1/preregistration.json"]).read()
            for forbidden in (b"system_identifier", b"server_addr", b"server_port", b"postmaster_start_time",
                              b"host_fingerprint_sha256", b"host_probe_sha256", b"token_hmac_key_sha256",
                              b"data_directory", b"unix_socket_directories", b"/var/lib/", b"/var/run/",
                              b"10.1.2.3", b"agent_native"):
                self.assertNotIn(forbidden, public_probe + public_prereg)
            self.assertEqual(manifest["preregistration_sha256"], prereg_sha)
            self.assertEqual(manifest["published_preregistration_sha256"],
                             hashlib.sha256(public_prereg).hexdigest())
            self.assertNotEqual(manifest["published_preregistration_sha256"], prereg_sha)

    def test_rejects_unexpected_files(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "evidence"
            root.mkdir()
            prereg_sha = self.make_bundle(root)
            (root / "pg-credentials.env").write_text("T02_RUST_DSN=postgresql://secret\n")
            with self.assertRaisesRegex(ValueError, "non-allow-listed"):
                safe_bundle(root, SOURCE, IMAGE, prereg_sha, "run-2", Path(temp) / "x.tar.gz")

    def test_rejects_credential_fields(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "evidence"
            root.mkdir()
            prereg_sha = self.make_bundle(root)
            (root / "host-probe" / "host-probe.json").write_text(json.dumps({
                "source_sha": SOURCE, "image_ref": IMAGE, "database_password": "nope"
            }))
            with self.assertRaisesRegex(ValueError, "disallowed evidence field"):
                safe_bundle(root, SOURCE, IMAGE, prereg_sha, "run-3", Path(temp) / "x.tar.gz")

    def test_upload_and_authenticated_readback_verify_size_and_sha(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "evidence"
            root.mkdir()
            prereg_sha = self.make_bundle(root)
            uploaded = {}
            release = {
                "id": 9,
                "upload_url": "https://uploads.github.com/repos/mojtaba-arvin/agent-native/releases/9/assets{?name,label}",
                "html_url": "https://github.com/mojtaba-arvin/agent-native/releases/tag/t02-preflight-test",
                "assets": [],
            }

            def fake_request(method, url, token, payload=None, content_type="application/vnd.github+json"):
                if method == "GET" and "/releases/tags/" in url:
                    raise MODULE.urllib.error.HTTPError(url, 404, "Not Found", {}, None)
                if method == "POST" and url.endswith("/releases"):
                    release.update({"tag_name": payload["tag_name"], "draft": False, "prerelease": False, "body": payload["body"]})
                    return json.dumps(release).encode(), {}
                if method == "POST" and "uploads.github.com" in url:
                    asset_id = 77 + len(uploaded)
                    name = url.split("name=", 1)[1]
                    uploaded[asset_id] = payload
                    asset = {
                        "id": asset_id, "name": name, "state": "uploaded", "size": len(payload),
                        "browser_download_url": "https://github.com/mojtaba-arvin/agent-native/releases/download/test/" + name,
                    }
                    release["assets"].append(asset)
                    return json.dumps(asset).encode(), {}
                if method == "GET" and "/releases/assets/" in url:
                    return uploaded[int(url.rsplit("/", 1)[1])], {}
                if method == "PATCH" and url.endswith("/releases/9"):
                    release["body"] = payload["body"]
                    return json.dumps(release).encode(), {}
                raise AssertionError((method, url))

            with patch.dict("os.environ", {"GH_TOKEN": "test-token"}), patch.object(MODULE, "request", side_effect=fake_request):
                receipt = MODULE.publish(root, SOURCE, IMAGE, prereg_sha)

            self.assertEqual(receipt["status"], "verified")
            self.assertEqual(receipt["asset_size"], len(uploaded[77]))
            self.assertEqual(receipt["asset_sha256"], hashlib.sha256(uploaded[77]).hexdigest())
            self.assertIn("receipt_url", receipt)
            self.assertEqual(receipt["receipt_sha256"], hashlib.sha256(uploaded[78]).hexdigest())
            self.assertIn(receipt["receipt_sha256"], release["body"])
            receipt_document = json.loads(uploaded[78])
            self.assertEqual(receipt_document["preregistration_sha256"], prereg_sha)
            assert_receipt_schema(
                self,
                Path(__file__).resolve().parents[3] / "schemas/t02-preflight-evidence-receipt-v1.schema.json",
                receipt_document,
            )
            self.assertEqual(receipt_document["published_preregistration_sha256"], receipt["published_preregistration_sha256"])


    def test_explicit_preflight_run_id_is_validated_and_reused(self):
        run_id = "20270101T065356Z-66a41891f179"
        self.assertEqual(MODULE.resolve_run_id(run_id), run_id)
        with self.assertRaisesRegex(ValueError, "invalid T02 preflight run ID"):
            MODULE.resolve_run_id("not-a-preflight-run-id")

    def test_readback_mismatch_fails_without_receipt_asset(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "evidence"
            root.mkdir()
            prereg_sha = self.make_bundle(root)
            uploads = []
            release = {
                "id": 9,
                "upload_url": "https://uploads.github.com/repos/mojtaba-arvin/agent-native/releases/9/assets{?name,label}",
                "html_url": "https://github.com/mojtaba-arvin/agent-native/releases/tag/t02-preflight-test",
                "assets": [],
            }
            def fake_request(method, url, token, payload=None, content_type="application/vnd.github+json"):
                if method == "GET" and "/releases/tags/" in url:
                    raise MODULE.urllib.error.HTTPError(url, 404, "Not Found", {}, None)
                if method == "POST" and url.endswith("/releases"):
                    release.update({"tag_name": payload["tag_name"], "draft": False, "prerelease": False, "body": payload["body"]})
                    return json.dumps(release).encode(), {}
                if method == "POST" and "uploads.github.com" in url:
                    uploads.append(url)
                    return json.dumps({"id": 77, "name": url.split("name=", 1)[1], "state": "uploaded",
                                       "size": len(payload), "browser_download_url": "https://github.com/x/asset"}).encode(), {}
                if method == "GET" and "/releases/assets/" in url:
                    return b"tampered", {}
                if method == "PATCH":
                    self.fail("release must not be marked verified after read-back mismatch")
                raise AssertionError((method, url))
            with patch.dict("os.environ", {"GH_TOKEN": "test-token"}), patch.object(MODULE, "request", side_effect=fake_request):
                with self.assertRaisesRegex(RuntimeError, "read-back"):
                    MODULE.publish(root, SOURCE, IMAGE, prereg_sha)
            self.assertEqual(len(uploads), 1)
            self.assertIn("t02-preflight-evidence-", uploads[0])

    def test_rejects_changed_preregistration_digest(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "evidence"
            root.mkdir()
            self.make_bundle(root)
            with self.assertRaisesRegex(ValueError, "preregistration SHA-256 changed"):
                safe_bundle(root, SOURCE, IMAGE, "0" * 64, "run-4", Path(temp) / "x.tar.gz")


    def test_exact_precreated_release_tag_override_is_validated(self):
        with patch.dict(os.environ, {"T02_PREFLIGHT_RELEASE_TAG": "t02-ci-probe-20261228-preflight"}):
            self.assertEqual(
                MODULE.resolve_release_tag(
                    "T02_PREFLIGHT_RELEASE_TAG",
                    "T02_PREFLIGHT_RELEASE_TAG_PREFIX",
                    "t02-preflight",
                    "run-1",
                    "preflight",
                ),
                "t02-ci-probe-20261228-preflight",
            )
        with patch.dict(os.environ, {"T02_PREFLIGHT_RELEASE_TAG": "t02-ci/probe"}):
            with self.assertRaisesRegex(ValueError, "invalid T02 preflight Release tag"):
                MODULE.resolve_release_tag(
                    "T02_PREFLIGHT_RELEASE_TAG",
                    "T02_PREFLIGHT_RELEASE_TAG_PREFIX",
                    "t02-preflight",
                    "run-1",
                    "preflight",
                )


    def test_gateway_precreated_release_is_reused_without_release_create(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "evidence"
            root.mkdir()
            prereg_sha = self.make_bundle(root)
            tag = "t02-ci-123456789-1-preflight"
            uploaded = {}
            gateway_body = (
                "gateway-evidence-release:v1\n"
                "t02-gateway-precreated:v1\n"
                "role:preflight\n"
                f"tag_name:{tag}\n"
                f"source_sha:{SOURCE}\n"
                "workflow_path:.github/workflows/t02-image.yml\n"
                "workflow_run_id:123456789\n"
                "workflow_run_attempt:1\n"
            )
            release = {
                "id": 91,
                "tag_name": tag,
                "draft": False,
                "prerelease": False,
                "body": gateway_body,
                "upload_url": "https://uploads.github.com/repos/mojtaba-arvin/agent-native/releases/91/assets{?name,label}",
                "html_url": "https://github.com/mojtaba-arvin/agent-native/releases/tag/" + tag,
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
                    asset_id = 100 + len(uploaded)
                    name = MODULE.urllib.parse.unquote(url.split("name=", 1)[1])
                    uploaded[asset_id] = payload
                    asset = {
                        "id": asset_id, "name": name, "state": "uploaded", "size": len(payload),
                        "browser_download_url": "https://github.com/mojtaba-arvin/agent-native/releases/download/" + tag + "/" + name,
                    }
                    release["assets"].append(asset)
                    return json.dumps(asset).encode(), {}
                if method == "GET" and "/releases/assets/" in url:
                    return uploaded[int(url.rsplit("/", 1)[1])], {}
                if method == "PATCH" and url.endswith("/releases/91"):
                    release["body"] = payload["body"]
                    return json.dumps(release).encode(), {}
                if method == "GET" and url.endswith("/releases/91"):
                    return json.dumps(release).encode(), {}
                raise AssertionError((method, url))

            with patch.dict(os.environ, {
                "GH_TOKEN": "test-token",
                "T02_REQUIRE_GATEWAY_PRECREATED": "1",
                "T02_PREFLIGHT_RELEASE_TAG": tag,
                "GITHUB_RUN_ID": "987654321",
                "GITHUB_RUN_ATTEMPT": "2",
            }), patch.object(MODULE, "request", side_effect=fake_request):
                receipt = MODULE.publish(root, SOURCE, IMAGE, prereg_sha)

            self.assertEqual(receipt["status"], "verified")
            self.assertEqual(release_posts, [])
            self.assertEqual(len(release["assets"]), 2)
            self.assertEqual(release["body"].split("\n\n", 1)[0], gateway_body.rstrip())
            self.assertEqual(release["body"].count("gateway-evidence-release:v1"), 1)
            self.assertIn("Public T02 preflight evidence.", release["body"])
            self.assertIn("workflow_run_attempt:1", release["body"].splitlines())


    def test_gateway_precreated_release_rejects_mismatched_run_binding(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "evidence"
            root.mkdir()
            prereg_sha = self.make_bundle(root)
            tag = "t02-ci-123456789-1-preflight"
            release = {
                "id": 93, "tag_name": tag, "draft": False, "prerelease": False,
                "body": (
                    "gateway-evidence-release:v1\n"
                    "t02-gateway-precreated:v1\n"
                    "role:preflight\n"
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
                "T02_PREFLIGHT_RELEASE_TAG": tag,
                "GITHUB_RUN_ID": "123456789",
                "GITHUB_RUN_ATTEMPT": "1",
            }), patch.object(MODULE, "request", side_effect=fake_request):
                with self.assertRaisesRegex(RuntimeError, "exact Gateway run binding"):
                    MODULE.publish(root, SOURCE, IMAGE, prereg_sha)


    def test_gateway_precreated_release_rejects_noncanonical_tag(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "evidence"
            root.mkdir()
            prereg_sha = self.make_bundle(root)
            tag = "t02-ci-123456789-preflight"
            release = {
                "id": 95, "tag_name": tag, "draft": False, "prerelease": False,
                "body": "gateway-evidence-release:v1",
            }

            def fake_request(method, url, token, payload=None, content_type="application/vnd.github+json"):
                if method == "GET" and "/releases/tags/" in url:
                    return json.dumps(release).encode(), {}
                self.fail("publisher must reject noncanonical Gateway tag before upload")

            with patch.dict(os.environ, {
                "GH_TOKEN": "test-token",
                "T02_REQUIRE_GATEWAY_PRECREATED": "1",
                "T02_PREFLIGHT_RELEASE_TAG": tag,
                "GITHUB_RUN_ID": "987654321",
                "GITHUB_RUN_ATTEMPT": "2",
            }), patch.object(MODULE, "request", side_effect=fake_request):
                with self.assertRaisesRegex(RuntimeError, "tag does not identify an exact Gateway run"):
                    MODULE.publish(root, SOURCE, IMAGE, prereg_sha)

    def test_gateway_precreated_release_is_required_when_configured(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "evidence"
            root.mkdir()
            prereg_sha = self.make_bundle(root)
            tag = "t02-ci-123456789-1-preflight"

            def fake_request(method, url, token, payload=None, content_type="application/vnd.github+json"):
                if method == "GET" and "/releases/tags/" in url:
                    raise MODULE.urllib.error.HTTPError(url, 404, "Not Found", {}, None)
                if method == "POST" and url.endswith("/releases"):
                    self.fail("publisher must not create a Release with GITHUB_TOKEN in Gateway-required mode")
                raise AssertionError((method, url))

            with patch.dict(os.environ, {
                "GH_TOKEN": "test-token",
                "T02_REQUIRE_GATEWAY_PRECREATED": "1",
                "T02_PREFLIGHT_RELEASE_TAG": tag,
            }), patch.object(MODULE, "request", side_effect=fake_request):
                with self.assertRaisesRegex(RuntimeError, "Gateway-precreated T02 preflight Release"):
                    MODULE.publish(root, SOURCE, IMAGE, prereg_sha)



if __name__ == "__main__":
    unittest.main()
