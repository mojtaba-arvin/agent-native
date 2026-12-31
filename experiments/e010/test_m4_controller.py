from __future__ import annotations

import json
import os
import pwd
import shutil
import socket
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from pathlib import Path

import controller_runtime

from controller_issuer import create_key, issue_attestations, issue_rollback_attestations, stage_candidate
from controller_setup import setup

from controller_runtime import (
    ControllerError, ControllerStore, DevelopmentController, canonical,
    digest, initial_revision, load_config,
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

    def test_operator_setup_defaults_to_disabled_and_requires_explicit_dev_enablement(self):
        default_root = self.root / "setup-default"
        enabled_root = self.root / "setup-enabled"
        default = setup(
            str(default_root), operator_uid=self.uid + 1, writer_uid=self.uid + 2,
        )
        self.assertFalse(default["enabled"])
        default_config = load_config(str(default_root / "controller.json"))
        self.assertFalse(default_config["enabled"])
        self.assertEqual(default_config["target_id"], "dev-catalog")

        enabled = setup(
            str(enabled_root), operator_uid=self.uid + 1, writer_uid=self.uid + 2,
            enable_development_apply=True,
        )
        self.assertTrue(enabled["enabled"])
        enabled_config = load_config(str(enabled_root / "controller.json"))
        self.assertTrue(enabled_config["enabled"])
        self.assertTrue((enabled_root / "candidates" / (enabled["candidate_revision"] + ".json")).is_file())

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

    def test_controller_rejects_non_dev_target_id_and_service_before_mutation(self):
        for request_id, field, value in (
            ("m4-target-guard-0001", "target_id", "prod-catalog"),
            ("m4-target-guard-0002", "service_id", "other-service"),
        ):
            with self.subTest(field=field):
                request = self.request(request_id)
                request[field] = value
                result = self.controller.handle(request, self.config["operator_uid"])
                self.assertEqual(result["error"], "development_target_only")
                self.assertEqual(self.controller.store.active()["revision"], initial_revision())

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
        reapply = self.request("m4-reapply-after-rollback-0001")
        rejected = self.controller.handle(reapply, self.config["operator_uid"])
        self.assertEqual(rejected["error"], "change_set_already_applied")
        self.assertEqual(self.controller.store.active()["revision"], initial_revision())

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

    def test_actual_unix_socket_rejects_writer_and_cross_process_apply_race(self):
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
        socket_paths = [share / "controller-a.sock", share / "controller-b.sock"]
        config_paths = [self.root / "controller-a.json", self.root / "controller-b.json"]
        Path(self.config["database_path"]).parent.mkdir(mode=0o700, exist_ok=True)
        os.chmod(Path(self.config["database_path"]).parent, 0o700)
        for socket_path, config_path in zip(socket_paths, config_paths):
            config = {**self.config, "socket_path": str(socket_path), "operator_uid": 0, "writer_uid": writer_uid}
            config_path.write_text(json.dumps(config, sort_keys=True), encoding="utf-8")
            os.chmod(config_path, 0o600)

        server_script = Path(__file__).with_name("controller_runtime.py")
        servers = [
            subprocess.Popen(
                [sys.executable, str(server_script), "serve", "--config", str(config_path)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            for config_path in config_paths
        ]
        try:
            deadline = time.monotonic() + 10
            while not all(path.exists() for path in socket_paths) and time.monotonic() < deadline:
                if any(server.poll() is not None for server in servers):
                    self.fail("controller process exited before creating its socket")
                time.sleep(0.05)
            self.assertTrue(all(path.exists() for path in socket_paths))

            client = share / "isolated-client.py"
            client_python = shutil.which("python3") or "/usr/bin/python3"
            client.write_text(
                "import argparse,json,socket,time\n"
                "p=argparse.ArgumentParser();p.add_argument('--socket',required=True);p.add_argument('--request-file',required=True);p.add_argument('--no-send',action='store_true');p.add_argument('--trickle',action='store_true');a=p.parse_args()\n"
                "r=json.load(open(a.request_file,encoding='utf-8'));s=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);s.settimeout(15);s.connect(a.socket)\n"
                "send_rejected=False\n"
                "if a.trickle:\n"
                " s.sendall(b'{')\n"
                " time.sleep(6)\n"
                " s.sendall(bytes([34]))\n"
                "elif not a.no_send:\n"
                " try:s.sendall(json.dumps(r,separators=(',',':')).encode()+bytes([10]))\n"
                " except (BrokenPipeError,ConnectionResetError):send_rejected=True\n"
                "d=b''\n"
                "while bytes([10]) not in d:\n"
                " try:chunk=s.recv(4096)\n"
                " except (BrokenPipeError,ConnectionResetError):break\n"
                " if not chunk:break\n"
                " d+=chunk\n"
                "if not d and not a.no_send and not a.trickle:send_rejected=True\n"
                "if d:\n"
                " result=json.loads(d.split(bytes([10]),1)[0])\n"
                " print(json.dumps(result,sort_keys=True));s.close()\n"
                " raise SystemExit(0 if result.get('ok') else 2)\n"
                "if send_rejected:\n"
                " print(json.dumps({'ok':False,'error':'unauthorized_os_principal','transport':'peer-credential-close'},sort_keys=True));s.close();raise SystemExit(2)\n"
                "s.close();raise SystemExit(1)\n",
                encoding="utf-8",
            )
            os.chmod(client, 0o644)
            request_one = self.request("m4-os-peer-race-request-0001")
            request_two = self.request("m4-os-peer-race-request-0002")
            request_paths = [share / "request-one.json", share / "request-two.json"]
            for path, request in zip(request_paths, (request_one, request_two)):
                path.write_text(json.dumps(request, sort_keys=True), encoding="utf-8")
                os.chmod(path, 0o644)

            unauthenticated_probe = subprocess.run([
                "sudo", "-n", "-u", "nobody", "--", client_python, str(client),
                "--socket", str(socket_paths[0]), "--request-file", str(request_paths[0]),
                "--no-send",
            ], capture_output=True, text=True, check=False, timeout=5)
            self.assertEqual(unauthenticated_probe.returncode, 2, unauthenticated_probe.stderr)
            self.assertEqual(
                json.loads(unauthenticated_probe.stdout)["error"],
                "unauthorized_os_principal",
            )

            operator_timeout_started = time.monotonic()
            operator_timeout_probe = subprocess.run([
                "sudo", "-n", "-u", "root", "--", client_python, str(client),
                "--socket", str(socket_paths[0]), "--request-file", str(request_paths[0]),
                "--trickle",
            ], capture_output=True, text=True, check=False, timeout=13)
            operator_timeout_elapsed = time.monotonic() - operator_timeout_started
            self.assertLess(operator_timeout_elapsed, 13)
            self.assertEqual(operator_timeout_probe.returncode, 2, operator_timeout_probe.stderr)
            self.assertEqual(
                json.loads(operator_timeout_probe.stdout)["error"],
                "request_timeout",
            )

            writer_before_revision = self.controller.store.active()["revision"]
            writer = subprocess.run([
                "sudo", "-n", "-u", "nobody", "--", client_python, str(client),
                "--socket", str(socket_paths[0]), "--request-file", str(request_paths[0]),
            ], capture_output=True, text=True, check=False, timeout=5)
            self.assertEqual(writer.returncode, 2, writer.stderr)
            self.assertEqual(json.loads(writer.stdout)["error"], "unauthorized_os_principal")
            self.assertEqual(self.controller.store.active()["revision"], writer_before_revision)

            operators = [
                subprocess.Popen([
                    "sudo", "-n", "-u", "root", "--", client_python, str(client),
                    "--socket", str(socket_path), "--request-file", str(request_path),
                ], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                for socket_path, request_path in zip(socket_paths, request_paths)
            ]
            outcomes = []
            for operator in operators:
                stdout, stderr = operator.communicate(timeout=30)
                outcomes.append((operator.returncode, json.loads(stdout), stderr))
            self.assertEqual(sum(1 for code, result, _ in outcomes if code == 0 and result.get("ok")), 1)
            failures = [result.get("error") for code, result, _ in outcomes if code != 0]
            self.assertEqual(failures, ["stale_base_revision"])

            key_read = subprocess.run([
                "sudo", "-n", "-u", "nobody", "--", "cat", str(self.key_path),
            ], capture_output=True, check=False)
            self.assertNotEqual(key_read.returncode, 0)

            store = ControllerStore(self.config["database_path"])
            self.assertEqual(store.active()["revision"], request_one["candidate_revision"])
            with store._db() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM audit WHERE event_type='apply'").fetchone()[0], 1)
            store.verify_integrity()
        finally:
            for server in servers:
                server.terminate()
            for server in servers:
                try:
                    server.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait(timeout=5)



    def test_controller_store_closes_every_read_connection(self):
        class TrackingConnection(sqlite3.Connection):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.closed_for_test = False

            def close(self):
                self.closed_for_test = True
                super().close()

        opened = []
        real_connect = sqlite3.connect

        def tracked_connect(*args, **kwargs):
            kwargs["factory"] = TrackingConnection
            connection = real_connect(*args, **kwargs)
            opened.append(connection)
            return connection

        database = str(self.root / "connection-lifecycle.sqlite")
        with patch("controller_runtime.sqlite3.connect", side_effect=tracked_connect):
            store = ControllerStore(database)
            store.active()
            store.verify_integrity()
            store.candidate_payload(initial_revision())
            self.assertIsNone(store.get_apply("m4-missing-apply-request"))
            self.assertIsNone(store.get_rollback("m4-missing-rollback-request"))

        self.assertGreaterEqual(len(opened), 6)
        self.assertTrue(
            all(connection.closed_for_test for connection in opened),
            "ControllerStore leaked one or more SQLite connections",
        )



    def test_restart_rejects_tampered_candidate_payload(self):
        revision = self.controller.store.active()["revision"]
        connection = self.controller.store._db()
        try:
            connection.execute(
                "UPDATE candidates SET payload=? WHERE revision=?",
                (b'{"tampered":true}', revision),
            )
        finally:
            connection.close()

        with self.assertRaises(ControllerError) as caught:
            ControllerStore(self.config["database_path"])
        self.assertEqual(caught.exception.code, "candidate_store_corrupt")

    def test_restart_rejects_tampered_audit_chain(self):
        request = self.request()
        result = self.controller.handle(request, self.config["operator_uid"])
        self.assertTrue(result["ok"])

        connection = self.controller.store._db()
        try:
            connection.execute(
                "UPDATE audit SET from_revision=? WHERE request_id=? AND event_type='apply'",
                ("f" * 64, request["request_id"]),
            )
        finally:
            connection.close()

        with self.assertRaises(ControllerError) as caught:
            ControllerStore(self.config["database_path"])
        self.assertEqual(caught.exception.code, "journal_active_mismatch")


if __name__ == "__main__":
    unittest.main()
