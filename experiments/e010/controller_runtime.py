"""Development-only M4 controller. No production target or credential path exists."""
from __future__ import annotations

import hashlib
from contextlib import closing
import hmac
import json
import os
import re
import socket
import sqlite3
import stat
import struct
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
E009 = ROOT / "experiments" / "e009"
E004 = ROOT / "experiments" / "e004"
E005 = ROOT / "experiments" / "e005"
for path in (E004, E009, E005):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))
from kernel import load_service_ir  # noqa: E402

MAX_BYTES = 256 * 1024
REQUEST_TIMEOUT_SECONDS = 10
ISSUER = "agent-native-m4-attestor"
FIELDS = {
    "schema_version", "operation", "request_id", "target_environment",
    "target_id", "service_id", "base_revision", "candidate_revision",
    "candidate_artifact_digest", "proposal_digest", "change_set_id",
    "validation_attestation", "plan_attestation", "effects", "policy_version",
    "apply_request_id",
}


class ControllerError(ValueError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class CommitAckLost(RuntimeError):
    pass


def canonical(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def strict_loads(raw: bytes) -> Any:
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ControllerError("duplicate_json_key")
            result[key] = value
        return result
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=pairs, parse_constant=lambda _: (_ for _ in ()).throw(ControllerError("non_finite_json_number")))
    except UnicodeDecodeError as error:
        raise ControllerError("invalid_utf8") from error
    except json.JSONDecodeError as error:
        raise ControllerError("invalid_json") from error


def get_initial_ir() -> dict:
    return load_service_ir((E009 / "catalog.an").read_text(encoding="utf-8"))


def initial_revision() -> str:
    return digest(canonical(get_initial_ir()))


def initial_payload() -> bytes:
    ir = get_initial_ir()
    return canonical({"schema_version": 1, "service_id": "catalog", "revision": digest(canonical(ir)), "ir": ir})


def _owned_file(path: Path, uid: int, mode: int | None = None):
    if path.is_symlink() or not path.is_file():
        raise ControllerError("protected_file_invalid")
    info = path.stat()
    if info.st_uid != uid or stat.S_IMODE(info.st_mode) & 0o022:
        raise ControllerError("protected_file_owner_or_mode_invalid")
    if mode is not None and stat.S_IMODE(info.st_mode) != mode:
        raise ControllerError("protected_file_mode_invalid")
    return info


def load_config(path: str) -> dict:
    p = Path(path)
    config = strict_loads(p.read_bytes())
    allowed = {
        "enabled", "target_environment", "target_id", "service_id",
        "controller_uid", "operator_uid", "writer_uid", "policy_version",
        "socket_path", "database_path", "candidate_root", "key_path",
    }
    uid = os.geteuid()
    _owned_file(p, uid)
    if not isinstance(config, dict) or set(config) != allowed or type(config.get("enabled")) is not bool:
        raise ControllerError("controller_config_invalid")
    if config["controller_uid"] != uid or config["target_environment"] != "development":
        raise ControllerError("controller_identity_or_environment_invalid")
    if config["target_id"] != "dev-catalog" or config["service_id"] != "catalog":
        raise ControllerError("controller_target_not_allowlisted")
    if len({config["controller_uid"], config["operator_uid"], config["writer_uid"]}) != 3:
        raise ControllerError("controller_principal_separation_invalid")
    if not config["policy_version"]:
        raise ControllerError("controller_policy_version_missing")
    _owned_file(Path(config["key_path"]), uid, 0o600)
    root = Path(config["candidate_root"])
    if root.is_symlink() or not root.is_dir() or root.stat().st_uid != uid or stat.S_IMODE(root.stat().st_mode) & 0o077:
        raise ControllerError("candidate_root_permissions_invalid")
    return config


def sign(key: bytes, payload: dict) -> dict:
    return {"payload": payload, "signature": hmac.new(key, canonical(payload), hashlib.sha256).hexdigest()}


def verify(key: bytes, envelope: Any, expected: dict, kind: str):
    if not isinstance(envelope, dict) or set(envelope) != {"payload", "signature"}:
        raise ControllerError("attestation_schema_invalid")
    payload = envelope["payload"]
    if not isinstance(payload, dict) or set(payload) != set(expected) | {"kind", "issuer", "issued_at", "expires_at"}:
        raise ControllerError("attestation_schema_invalid")
    if any(payload.get(k) != v for k, v in expected.items()) or payload["kind"] != kind or payload["issuer"] != ISSUER:
        raise ControllerError("attestation_binding_mismatch")
    try:
        issued = datetime.fromisoformat(payload["issued_at"].replace("Z", "+00:00"))
        expires = datetime.fromisoformat(payload["expires_at"].replace("Z", "+00:00"))
    except (AttributeError, TypeError, ValueError) as error:
        raise ControllerError("attestation_time_invalid") from error
    now = datetime.now(timezone.utc)
    if issued.tzinfo is None or expires.tzinfo is None or issued > now + timedelta(seconds=30) or expires <= now or expires - issued > timedelta(minutes=5):
        raise ControllerError("attestation_expired_or_unbounded")
    actual = hmac.new(key, canonical(payload), hashlib.sha256).hexdigest()
    if not isinstance(envelope["signature"], str) or not hmac.compare_digest(actual, envelope["signature"]):
        raise ControllerError("attestation_signature_invalid")


def read_candidate(config: dict, revision: str) -> bytes:
    if len(revision) != 64 or any(c not in "0123456789abcdef" for c in revision):
        raise ControllerError("candidate_revision_invalid")
    path = Path(config["candidate_root"]) / (revision + ".json")
    _owned_file(path, config["controller_uid"], 0o400)
    raw = path.read_bytes()
    if len(raw) > 1024 * 1024:
        raise ControllerError("candidate_too_large")
    return raw


def run_candidate_checks(payload: bytes) -> dict:
    script = Path(__file__).with_name("controller_checks.py")
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "PYTHONPATH": str(ROOT)}
    try:
        result = subprocess.run([sys.executable, str(script)], input=payload, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=20, check=False, env=env)
    except subprocess.TimeoutExpired as error:
        raise ControllerError("candidate_checks_timeout") from error
    if result.returncode:
        raise ControllerError("candidate_conformance_or_health_failed")
    evidence = strict_loads(result.stdout)
    if not isinstance(evidence, dict) or evidence.get("conformance") != "passed" or evidence.get("health") != "passed":
        raise ControllerError("candidate_check_evidence_invalid")
    return evidence


class ControllerStore:
    """Single SQLite transaction authority for immutable bytes, journal, and active revision."""
    def __init__(self, path: str, service_id: str = "catalog"):
        self.path, self.service_id = path, service_id
        database = Path(path)
        if database.is_symlink():
            raise ControllerError("database_path_symlink")
        database.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(database.parent, 0o700)
        previous_umask = os.umask(0o077)
        try:
            self._initialize_database()
        finally:
            os.umask(previous_umask)
        if database.exists():
            os.chmod(database, 0o600)
            if database.stat().st_uid != os.geteuid() or stat.S_IMODE(database.stat().st_mode) != 0o600:
                raise ControllerError("database_permissions_invalid")
        self.verify_integrity()

    def _initialize_database(self):
        with closing(self._db()) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
              CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY,v TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS candidates(revision TEXT PRIMARY KEY,artifact_digest TEXT NOT NULL,payload BLOB NOT NULL);
              CREATE TABLE IF NOT EXISTS active(service_id TEXT PRIMARY KEY,revision TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS applies(request_id TEXT PRIMARY KEY,base_revision TEXT NOT NULL,candidate_revision TEXT NOT NULL,proposal_digest TEXT NOT NULL,artifact_digest TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS rollbacks(request_id TEXT PRIMARY KEY,apply_request_id TEXT NOT NULL,from_revision TEXT NOT NULL,to_revision TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS audit(seq INTEGER PRIMARY KEY AUTOINCREMENT,request_id TEXT NOT NULL,event_type TEXT NOT NULL,from_revision TEXT NOT NULL,to_revision TEXT NOT NULL,details TEXT NOT NULL,UNIQUE(request_id,event_type));
            """)
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS unique_apply_change_set ON applies(proposal_digest,candidate_revision)")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS unique_rollback_apply ON rollbacks(apply_request_id)")
            row = db.execute("SELECT v FROM meta WHERE k='initial_revision'").fetchone()
            rev, payload = initial_revision(), initial_payload()
            if row is None:
                db.execute("INSERT INTO meta VALUES('initial_revision',?)", (rev,))
                db.execute("INSERT INTO candidates VALUES(?,?,?)", (rev, digest(payload), payload))
                db.execute("INSERT INTO active VALUES(?,?)", (self.service_id, rev))
            elif row["v"] != rev:
                raise ControllerError("initial_revision_changed")

    def _db(self):
        db = sqlite3.connect(self.path, timeout=15, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        return db

    def active(self) -> dict:
        with closing(self._db()) as db:
            row = db.execute("SELECT a.revision,c.payload,c.artifact_digest FROM active a JOIN candidates c ON c.revision=a.revision WHERE a.service_id=?", (self.service_id,)).fetchone()
            if row is None or digest(bytes(row["payload"])) != row["artifact_digest"]:
                raise ControllerError("active_revision_integrity_failed")
            return {"revision": row["revision"], "payload": bytes(row["payload"])}

    def verify_integrity(self):
        with closing(self._db()) as db:
            initial = db.execute("SELECT v FROM meta WHERE k='initial_revision'").fetchone()["v"]
            current = initial
            for event in db.execute("SELECT * FROM audit ORDER BY seq"):
                if event["from_revision"] != current:
                    raise ControllerError("journal_active_mismatch")
                current = event["to_revision"]
            active = db.execute("SELECT revision FROM active WHERE service_id=?", (self.service_id,)).fetchone()
            if active is None or active["revision"] != current:
                raise ControllerError("journal_active_mismatch")
            for row in db.execute("SELECT * FROM candidates"):
                if digest(bytes(row["payload"])) != row["artifact_digest"]:
                    raise ControllerError("candidate_store_corrupt")

    def apply(self, req: dict, payload: bytes, failpoint: str | None = None) -> dict:
        artifact = digest(payload)
        if artifact != req["candidate_artifact_digest"]:
            raise ControllerError("candidate_artifact_digest_mismatch")
        db = self._db()
        try:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute("SELECT * FROM applies WHERE request_id=?", (req["request_id"],)).fetchone()
            if old:
                if (old["base_revision"] != req["base_revision"]
                    or old["candidate_revision"] != req["candidate_revision"]
                    or old["proposal_digest"] != req["proposal_digest"]
                    or old["artifact_digest"] != artifact):
                    raise ControllerError("request_id_reuse_mismatch")
                db.execute("COMMIT")
                return {"applied": True, "replayed": True, "revision": old["candidate_revision"]}
            active = db.execute("SELECT revision FROM active WHERE service_id=?", (self.service_id,)).fetchone()
            if active is None or active["revision"] != req["base_revision"]:
                raise ControllerError("stale_base_revision")
            existing = db.execute("SELECT artifact_digest FROM candidates WHERE revision=?", (req["candidate_revision"],)).fetchone()
            if existing and existing["artifact_digest"] != artifact:
                raise ControllerError("candidate_revision_conflict")
            if not existing:
                db.execute("INSERT INTO candidates VALUES(?,?,?)", (req["candidate_revision"], artifact, payload))
            try:
                db.execute("INSERT INTO applies VALUES(?,?,?,?,?)", (req["request_id"], req["base_revision"], req["candidate_revision"], req["proposal_digest"], artifact))
            except sqlite3.IntegrityError as error:
                raise ControllerError("change_set_already_applied") from error
            if failpoint == "audit_insert":
                raise ControllerError("injected_audit_failure")
            details = json.dumps({"proposal_digest": req["proposal_digest"], "artifact_digest": artifact, "policy_version": req["policy_version"]}, sort_keys=True)
            db.execute("INSERT INTO audit(request_id,event_type,from_revision,to_revision,details) VALUES(?,?,?,?,?)",
                       (req["request_id"], "apply", req["base_revision"], req["candidate_revision"], details))
            changed = db.execute("UPDATE active SET revision=? WHERE service_id=? AND revision=?",
                                  (req["candidate_revision"], self.service_id, req["base_revision"]))
            if changed.rowcount != 1:
                raise ControllerError("active_revision_cas_failed")
            if failpoint == "before_commit":
                raise ControllerError("injected_precommit_failure")
            db.execute("COMMIT")
            if failpoint == "after_commit":
                raise CommitAckLost()
            return {"applied": True, "replayed": False, "revision": req["candidate_revision"]}
        except Exception:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
        finally:
            db.close()

    def candidate_payload(self, revision: str) -> tuple[bytes, str]:
        with closing(self._db()) as db:
            row = db.execute("SELECT payload,artifact_digest FROM candidates WHERE revision=?", (revision,)).fetchone()
            if row is None:
                raise ControllerError("candidate_revision_not_found")
            payload = bytes(row["payload"])
            if digest(payload) != row["artifact_digest"]:
                raise ControllerError("candidate_store_corrupt")
            return payload, row["artifact_digest"]

    def get_apply(self, request_id: str):
        with closing(self._db()) as db:
            row = db.execute("SELECT candidate_revision FROM applies WHERE request_id=?", (request_id,)).fetchone()
            return None if row is None else {"applied": True, "replayed": True, "recovered": True, "revision": row["candidate_revision"]}

    def rollback(self, req: dict, failpoint: str | None = None) -> dict:
        db = self._db()
        try:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute("SELECT * FROM rollbacks WHERE request_id=?", (req["request_id"],)).fetchone()
            if old:
                if (old["apply_request_id"] != req["apply_request_id"]
                    or old["from_revision"] != req["base_revision"]
                    or old["to_revision"] != req["candidate_revision"]):
                    raise ControllerError("rollback_request_reuse_mismatch")
                db.execute("COMMIT")
                return {"rolled_back": True, "replayed": True, "revision": old["to_revision"]}
            applied = db.execute("SELECT * FROM applies WHERE request_id=?", (req["apply_request_id"],)).fetchone()
            active = db.execute("SELECT revision FROM active WHERE service_id=?", (self.service_id,)).fetchone()
            if applied is None:
                raise ControllerError("rollback_apply_missing")
            if active is None or active["revision"] != applied["candidate_revision"]:
                raise ControllerError("stale_rollback_rejected")
            if req["base_revision"] != applied["candidate_revision"] or req["candidate_revision"] != applied["base_revision"]:
                raise ControllerError("rollback_binding_mismatch")
            prior = db.execute("SELECT payload,artifact_digest FROM candidates WHERE revision=?", (applied["base_revision"],)).fetchone()
            if prior is None or digest(bytes(prior["payload"])) != prior["artifact_digest"]:
                raise ControllerError("rollback_candidate_integrity_failed")
            try:
                db.execute("INSERT INTO rollbacks VALUES(?,?,?,?)", (req["request_id"], req["apply_request_id"], active["revision"], applied["base_revision"]))
            except sqlite3.IntegrityError as error:
                raise ControllerError("rollback_already_applied") from error
            if failpoint == "audit_insert":
                raise ControllerError("injected_audit_failure")
            details = json.dumps({"apply_request_id": req["apply_request_id"], "policy_version": req["policy_version"]}, sort_keys=True)
            db.execute("INSERT INTO audit(request_id,event_type,from_revision,to_revision,details) VALUES(?,?,?,?,?)",
                       (req["request_id"], "rollback", active["revision"], applied["base_revision"], details))
            changed = db.execute("UPDATE active SET revision=? WHERE service_id=? AND revision=?",
                                  (applied["base_revision"], self.service_id, active["revision"]))
            if changed.rowcount != 1:
                raise ControllerError("rollback_cas_failed")
            if failpoint == "before_commit":
                raise ControllerError("injected_precommit_failure")
            db.execute("COMMIT")
            if failpoint == "after_commit":
                raise CommitAckLost()
            return {"rolled_back": True, "replayed": False, "revision": applied["base_revision"]}
        except Exception:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
        finally:
            db.close()

    def get_rollback(self, request_id: str):
        with closing(self._db()) as db:
            row = db.execute("SELECT to_revision FROM rollbacks WHERE request_id=?", (request_id,)).fetchone()
            return None if row is None else {"rolled_back": True, "replayed": True, "recovered": True, "revision": row["to_revision"]}


class DevelopmentController:
    def __init__(self, config: dict, key: bytes):
        self.config, self.key = config, key
        self.store = ControllerStore(config["database_path"], config["service_id"])
        self.failpoint = None

    def _expected(self, req: dict) -> dict:
        expected = {k: req[k] for k in (
            "operation", "request_id", "target_environment", "target_id", "service_id",
            "base_revision", "candidate_revision", "candidate_artifact_digest",
            "proposal_digest", "change_set_id", "effects", "policy_version",
        )}
        if req["operation"] == "rollback":
            expected["apply_request_id"] = req["apply_request_id"]
        return expected

    def handle(self, req: Any, peer_uid: int) -> dict:
        try:
            if peer_uid != self.config["operator_uid"] or peer_uid in {self.config["controller_uid"], self.config["writer_uid"]}:
                raise ControllerError("unauthorized_os_principal")
            if not isinstance(req, dict) or not set(req).issubset(FIELDS) or not (FIELDS - {"apply_request_id"}).issubset(req):
                raise ControllerError("request_schema_invalid")
            if type(req["schema_version"]) is not int or req["schema_version"] != 1 or not isinstance(req["operation"], str) or req["operation"] not in {"apply", "rollback"}:
                raise ControllerError("request_schema_invalid")
            if not isinstance(req["request_id"], str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{15,127}", req["request_id"]):
                raise ControllerError("request_id_invalid")
            for field in ("base_revision", "candidate_revision", "candidate_artifact_digest", "proposal_digest", "change_set_id"):
                if not isinstance(req[field], str) or not re.fullmatch(r"[0-9a-f]{64}", req[field]):
                    raise ControllerError("request_digest_invalid")
            if req["operation"] == "rollback" and (
                not isinstance(req.get("apply_request_id"), str)
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{15,127}", req["apply_request_id"])
            ):
                raise ControllerError("request_schema_invalid")
            if req["operation"] == "rollback" and "apply_request_id" not in req:
                raise ControllerError("request_schema_invalid")
            if not self.config["enabled"]:
                raise ControllerError("development_apply_disabled")
            if (req["target_environment"], req["target_id"], req["service_id"]) != ("development", "dev-catalog", "catalog"):
                raise ControllerError("development_target_only")
            expected_effects = ["service.apply.sandbox"] if req["operation"] == "apply" else ["service.rollback.sandbox"]
            if req["policy_version"] != self.config["policy_version"] or req["effects"] != expected_effects:
                raise ControllerError("controller_policy_binding_mismatch")
            if req["change_set_id"] != req["proposal_digest"]:
                raise ControllerError("change_set_binding_mismatch")
            expected = self._expected(req)
            verify(self.key, req["validation_attestation"], expected, "validation")
            verify(self.key, req["plan_attestation"], expected, "plan")
            if req["operation"] == "apply":
                payload = read_candidate(self.config, req["candidate_revision"])
                if digest(payload) != req["candidate_artifact_digest"]:
                    raise ControllerError("candidate_artifact_digest_mismatch")
                candidate = strict_loads(payload)
                if not isinstance(candidate, dict):
                    raise ControllerError("candidate_binding_mismatch")
                if (candidate.get("revision") != req["candidate_revision"]
                    or candidate.get("base_revision") != req["base_revision"]
                    or candidate.get("proposal_digest") != req["proposal_digest"]
                    or digest(canonical(candidate.get("ir"))) != req["candidate_revision"]):
                    raise ControllerError("candidate_binding_mismatch")
                checks = run_candidate_checks(payload)
                try:
                    result = self.store.apply(req, payload, self.failpoint)
                except CommitAckLost:
                    result = self.store.get_apply(req["request_id"])
                    if result is None:
                        raise ControllerError("commit_outcome_unconfirmed")
                    result["recovered"] = True
                self.store.verify_integrity()
                result["checks"] = checks
                return {"ok": True, "result": result}
            active = self.store.active()
            _, prior_digest = self.store.candidate_payload(req["candidate_revision"])
            rollback_plan = {
                "operation": "rollback",
                "apply_request_id": req["apply_request_id"],
                "base_revision": req["base_revision"],
                "candidate_revision": req["candidate_revision"],
                "candidate_artifact_digest": req["candidate_artifact_digest"],
            }
            if (active["revision"] != req["base_revision"] or prior_digest != req["candidate_artifact_digest"]
                or digest(canonical(rollback_plan)) != req["proposal_digest"]):
                raise ControllerError("rollback_attestation_binding_mismatch")
            try:
                result = self.store.rollback(req, self.failpoint)
            except CommitAckLost:
                result = self.store.get_rollback(req["request_id"])
                if result is None:
                    raise ControllerError("rollback_outcome_unconfirmed")
                result["recovered"] = True
            self.store.verify_integrity()
            return {"ok": True, "result": result}
        except ControllerError as error:
            return {"ok": False, "error": error.code}
        except Exception:
            return {"ok": False, "error": "controller_internal_error"}


def send_request(path: str, request: dict) -> dict:
    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    client.settimeout(10)
    try:
        client.connect(path)
        client.sendall(canonical(request) + b"\n")
        data = bytearray()
        while len(data) <= MAX_BYTES:
            chunk = client.recv(4096)
            if not chunk:
                break
            data.extend(chunk)
            if b"\n" in chunk:
                break
        if len(data) > MAX_BYTES:
            raise ControllerError("response_too_large")
        return strict_loads(bytes(data).split(b"\n", 1)[0])
    finally:
        client.close()


def serve(config_path: str):
    config = load_config(config_path)
    key = Path(config["key_path"]).read_bytes()
    if len(key) < 32:
        raise ControllerError("controller_key_too_short")
    controller = DevelopmentController(config, key)
    sock_path = Path(config["socket_path"])
    if sock_path.is_symlink():
        raise ControllerError("socket_path_symlink")
    sock_path.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
    if sock_path.exists():
        sock_path.unlink()
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(sock_path))
    os.chmod(sock_path, 0o666)
    server.listen(16)
    try:
        while True:
            conn, _ = server.accept()
            with conn:
                try:
                    # Reject non-operator peers before reading request bytes. The socket is
                    # intentionally connectable across UIDs; SO_PEERCRED is the authority.
                    conn.settimeout(10)
                    _, uid, _ = struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))
                    if uid != config["operator_uid"]:
                        response = {"ok": False, "error": "unauthorized_os_principal"}
                    else:
                        data = bytearray()
                        request_deadline = time.monotonic() + REQUEST_TIMEOUT_SECONDS
                        while len(data) <= MAX_BYTES:
                            remaining = request_deadline - time.monotonic()
                            if remaining <= 0:
                                raise socket.timeout("request deadline exceeded")
                            conn.settimeout(remaining)
                            chunk = conn.recv(4096)
                            if not chunk:
                                break
                            data.extend(chunk)
                            if b"\n" in chunk:
                                break
                        if len(data) > MAX_BYTES:
                            response = {"ok": False, "error": "request_too_large"}
                        else:
                            response = controller.handle(strict_loads(bytes(data).split(b"\n", 1)[0]), uid)
                except socket.timeout:
                    response = {"ok": False, "error": "request_timeout"}
                except ControllerError as error:
                    response = {"ok": False, "error": error.code}
                except Exception:
                    response = {"ok": False, "error": "controller_internal_error"}
                conn.sendall(canonical(response) + b"\n")
    finally:
        server.close()
        if sock_path.exists() and not sock_path.is_symlink():
            sock_path.unlink()


def write_default_config(path: str, *, socket_path: str, database_path: str, candidate_root: str, key_path: str, operator_uid: int, writer_uid: int) -> dict:
    uid = os.geteuid()
    config = {
        "enabled": False, "target_environment": "development", "target_id": "dev-catalog",
        "service_id": "catalog", "controller_uid": uid, "operator_uid": operator_uid,
        "writer_uid": writer_uid, "policy_version": "m4-dev-v1", "socket_path": socket_path,
        "database_path": database_path, "candidate_root": candidate_root, "key_path": key_path,
    }
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(canonical(config) + b"\n")
        stream.flush()
        os.fsync(stream.fileno())
    return config


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["serve"])
    parser.add_argument("--config", required=True)
    args = parser.parse_args()
    serve(args.config)
