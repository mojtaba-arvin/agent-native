from __future__ import annotations

import json
import os
import pwd
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from controller_issuer import create_key, issue_attestations, issue_rollback_attestations, stage_candidate
from controller_runtime import (
    ControllerError, ControllerStore, DevelopmentController, canonical,
    digest, initial_revision,
)


class M4DevelopmentControllerTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="agent-native-m4-")
        self.root = Path(self.temporary.name)
        self.uid = os.geteuid()
        self.candidate_root = self.root / "candidates"
        self.candidate_root.mkdir(mode=0o700)
        self.key_path = self.root / "attestor.key"
        self.key = create_key(str(self.key_path))
        stage_candidate(str(self.candidate_root), controller_uid=self.uid)
        self.config = {
            "enabled": True,
            "target_environment": "development",
            "target_id": "dev-catalog",
            "service_id": "catalog",
            "controller_uid": self.uid,
            "operator_uid": self.uid + 1,
            "writer_uid": self.uid + 2,
            "policy_version": "m4-dev-v1",
            "socket_path": str(self.root / "controller.sock"),
            "database_path": str(self.root / "controller" / "state.sqlite"),
            "candidate_root": str(self.candidate_root),
            "key_path": str(self.key_path),
        }
        self.controller = DevelopmentController(self.config, self.key)

    def tearDown(self):
        self.temporary.cleanup()

    def request(self, request_id="m4-apply-request-0001"):
        return issue_attestations(
            str(self.candidate_root), str(self.key_path),
            controller_uid=self.uid, request_id=request_id,
        )["request"]

    def test_controller_is_development_only_and_disabled_by_default(self):
        request = self.request()
        self.controller.config["enabled"] = False
        result = self.controller.handle(request, self.config["operator_uid"])
        self.assertEqual(result, {"ok": False, "error": "development_apply_disabled"})
        self.assertEqual(self.controller.store.active()["revision"], initial_revision())
        self.controller.config["enabled"] = True
        request["target_environment"] = "production"
        self.assertEqual(
            self.controller.handle(request, self.config["operator_uid"])["error"],
            "development_target_only",
        )

    def test_exact_attested_candidate_is_published_and_replay_is_idempotent(self):
        request = self.request()
        result = self.controller.handle(request, self.config["operator_uid"])
        self.assertTrue(result["ok"])
        self.assertTrue(result["result"]["applied"])
        self.assertEqual(result["result"]["checks"]["conformance"], "passed")
        self.assertEqual(result["result"]["checks"]["health"], "passed")
        self.assertEqual(self.controller.store.active()["revision"], request["candidate_revision"])
        replay = self.controller.handle(request, self.config["operator_uid"])
        self.assertTrue(replay["ok"])
        self.assertTrue(replay["result"]["replayed"])
        self.controller.store.verify_integrity()

    def test_forged_attestation_and_altered_candidate_are_rejected(self):
        request = self.request()
        request["validation_attestation"]["payload"]["service_id"] = "other"
        forged = self.controller.handle(request, self.config["operator_uid"])
        self.assertEqual(forged["error"], "attestation_binding_mismatch")
        self.assertEqual(self.controller.store.active()["revision"], initial_revision())

        request = self.request("m4-apply-request-0002")
        request["candidate_revision"] = "f" * 64
        altered = self.controller.handle(request, self.config["operator_uid"])
        self.assertEqual(altered["error"], "attestation_binding_mismatch")
        self.assertEqual(self.controller.store.active()["revision"], initial_revision())

    def test_precommit_and_audit_failures_leave_previous_revision_active(self):
        for failpoint in ("before_commit", "audit_insert"):
            with self.subTest(failpoint=failpoint):
                request = self.request("m4-fail-" + failpoint)
                self.controller.failpoint = failpoint
                result = self.controller.handle(request, self.config["operator_uid"])
                self.assertFalse(result["ok"])
                self.assertEqual(self.controller.store.active()["revision"], initial_revision())
                self.controller.store.verify_integrity()
        self.controller.failpoint = None

    def test_commit_ack_loss_is_reconciled_without_duplicate_audit(self):
        request = self.request("m4-commit-ack-lost-0001")
        self.controller.failpoint = "after_commit"
        result = self.controller.handle(request, self.config["operator_uid"])
        self.assertTrue(result["ok"])
        self.assertTrue(result["result"]["recovered"])
        self.assertEqual(self.controller.store.active()["revision"], request["candidate_revision"])
        self.controller.failpoint = None
        replay = self.controller.handle(request, self.config["operator_uid"])
        self.assertTrue(replay["ok"])
        self.assertTrue(replay["result"]["replayed"])
        with self.controller.store._db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM audit WHERE event_type='apply'").fetchone()[0], 1)

    def test_conditional_rollback_and_lost_ack_recovery(self):
        apply_request = self.request("m4-apply-before-rollback-0001")
        applied = self.controller.handle(apply_request, self.config["operator_uid"])
        self.assertTrue(applied["ok"])
        rollback = issue_rollback_attestations(
            self.config["database_path"], str(self.key_path), controller_uid=self.uid,
            request_id="m4-rollback-request-0001", apply_request_id=apply_request["request_id"],
        )["request"]
        self.controller.failpoint = "after_commit"
        result = self.controller.handle(rollback, self.config["operator_uid"])
        self.assertTrue(result["ok"])
        self.assertTrue(result["result"]["recovered"])
        self.assertEqual(self.controller.store.active()["revision"], initial_revision())
        self.controller.store.verify_integrity()

    def test_stale_rollback_is_rejected(self):
        apply_request = self.request("m4-apply-before-stale-rollback")
        self.assertTrue(self.controller.handle(apply_request, self.config["operator_uid"])["ok"])
        rollback = issue_rollback_attestations(
            self.config["database_path"], str(self.key_path), controller_uid=self.uid,
            request_id="m4-stale-rollback", apply_request_id=apply_request["request_id"],
        )["request"]
        with self.controller.store._db() as db:
            fake_revision = "f" * 64
            fake_payload = b"later immutable candidate"
            db.execute("INSERT INTO candidates VALUES(?,?,?)", (fake_revision, digest(fake_payload), fake_payload))
            db.execute("UPDATE active SET revision=? WHERE service_id='catalog'", (fake_revision,))
        result = self.controller.handle(rollback, self.config["operator_uid"])
        self.assertEqual(result["error"], "rollback_attestation_binding_mismatch")

    def test_actual_unix_socket_rejects_writer_uid_and_accepts_operator_uid(self):
        if os.name != "posix" or not hasattr(socket, "SO_PEERCRED") or self.uid == 0 or not shutil.which("sudo"):
            self.skipTest("requires Linux SO_PEERCRED and a non-root runner with passwordless sudo")
        try:
            subprocess.run(["sudo", "-n", "true"], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            writer_uid = pwd.getpwnam("nobody").pw_uid
        except (subprocess.CalledProcessError, KeyError):
            self.skipTest("requires passwordless sudo and a nobody account")
        if writer_uid == self.uid:
            self.skipTest("writer and controller identities must differ")

        os.chmod(self.root, 0o755)
        share = self.root / "share"
        share.mkdir(mode=0o755)
        socket_path = share / "controller.sock"
        config_path = self.root / "controller.json"
        config = {**self.config, "socket_path": str(socket_path), "operator_uid": 0, "writer_uid": writer_uid}
        config_path.write_text(json.dumps(config, sort_keys=True), encoding="utf-8")
        os.chmod(config_path, 0o600)
        server = subprocess.Popen([
            sys.executable, str(Path(__file__).with_name("controller_runtime.py")),
            "serve", "--config", str(config_path),
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            deadline = time.monotonic() + 10
            while not socket_path.exists() and time.monotonic() < deadline:
                if server.poll() is not None:
                    self.fail("controller process exited before creating its socket")
                time.sleep(0.05)
            self.assertTrue(socket_path.exists())
            request_path = share / "request.json"
            request_path.write_text(json.dumps(self.request("m4-os-peer-request"), sort_keys=True), encoding="utf-8")
            os.chmod(request_path, 0o644)
            client = Path(__file__).with_name("controller_client.py")
            writer = subprocess.run([
                "sudo", "-n", "-u", "nobody", "--", sys.executable, str(client),
                "--socket", str(socket_path), "--request-file", str(request_path),
            ], capture_output=True, text=True, check=False)
            self.assertEqual(writer.returncode, 2)
            self.assertEqual(json.loads(writer.stdout)["error"], "unauthorized_os_principal")

            operator = subprocess.run([
                "sudo", "-n", "-u", "root", "--", sys.executable, str(client),
                "--socket", str(socket_path), "--request-file", str(request_path),
            ], capture_output=True, text=True, check=False)
            self.assertEqual(operator.returncode, 0, operator.stderr)
            self.assertTrue(json.loads(operator.stdout)["ok"])
            key_read = subprocess.run([
                "sudo", "-n", "-u", "nobody", "--", "cat", str(self.key_path),
            ], capture_output=True, check=False)
            self.assertNotEqual(key_read.returncode, 0)
        finally:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=5)


if __name__ == "__main__":
    unittest.main()
