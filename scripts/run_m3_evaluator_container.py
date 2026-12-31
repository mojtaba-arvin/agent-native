#!/usr/bin/env python3
"""Host-side artifact broker for the isolated M3 evaluator container.

This process never opens PostgreSQL connections and never receives a DSN. It
only prepares the internal Docker network, mounts agent artifacts read-only,
and returns validated public evaluator outputs.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import urlopen
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "experiments" / "e007" / "evaluator"))

from adapter import validate_run_lock  # noqa: E402
from scripts.m3_schema_validation import validate_document  # noqa: E402

DIGEST_IMAGE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/:@-]*@sha256:[a-f0-9]{64}$")
FORBIDDEN_OUTPUT_KEYS = {
    "dsn", "admin_dsn", "password", "reference_rows", "oracle_path",
    "oracle_contents", "raw_stdout", "raw_stderr", "private_logs",
    "m3_postgres_dsn", "m3_postgres_admin_dsn", "m3_postgres_admin_password",
    "m3_test_postgres_dsn", "expected_answer", "reference_value",
    "hidden_reference", "private_reference", "answer_key", "ground_truth",
    "seed", "seed_bytes", "fixture", "expected_assertions", "raw_trace",
    "private_evidence_contents", "private_evidence_archive", "oracle_assertions",
}


class BrokerError(RuntimeError):
    """Stable host-side failure without evaluator-private diagnostics."""


def _hidden_oracle_target_issue_matches(attestation: dict[str, Any], env: dict[str, str]) -> bool:
    """Bind the public hidden-oracle attestation to the workflow's current target issue."""
    target_issue_number = str(env.get("M3_TARGET_ISSUE_NUMBER", "")).strip()
    return (
        bool(re.fullmatch(r"[1-9][0-9]*", target_issue_number))
        and attestation.get("target_issue_number") == target_issue_number
    )


def _download_qualification_source(directory: Path) -> tuple[Path, Path, dict[str, Any]]:
    """Download only the pinned public UCI archive; never parse source rows on the host."""
    manifest_path = ROOT / "experiments" / "e007" / "reference-fixtures" / "m3-qualification-source.json"
    if manifest_path.is_symlink() or not manifest_path.is_file():
        raise BrokerError("qualification_source_manifest_missing")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise BrokerError("qualification_source_manifest_invalid") from error
    source_url = manifest.get("download_url")
    parsed = urlparse(str(source_url or ""))
    expected_digest = manifest.get("source_archive_sha256")
    if (
        manifest.get("qualification_eligible") is not True
        or parsed.scheme != "https"
        or parsed.hostname != "archive.ics.uci.edu"
        or not isinstance(expected_digest, str)
        or not re.fullmatch(r"[a-f0-9]{64}", expected_digest)
    ):
        raise BrokerError("qualification_source_provenance_invalid")
    archive_path = directory / "online-retail.zip"
    digest = hashlib.sha256()
    total_bytes = 0
    try:
        with urlopen(source_url, timeout=60) as response:
            final_url = urlparse(response.geturl())
            if final_url.scheme != "https" or final_url.hostname != "archive.ics.uci.edu":
                raise BrokerError("qualification_source_redirect_invalid")
            with archive_path.open("xb") as target:
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    total_bytes += len(chunk)
                    if total_bytes > 64 * 1024 * 1024:
                        raise BrokerError("qualification_source_archive_too_large")
                    digest.update(chunk)
                    target.write(chunk)
    except BrokerError:
        raise
    except Exception as error:
        raise BrokerError("qualification_source_download_failed") from error
    if total_bytes == 0 or digest.hexdigest() != expected_digest:
        raise BrokerError("qualification_source_archive_digest_mismatch")
    manifest_copy = directory / "m3-qualification-source.json"
    shutil.copyfile(manifest_path, manifest_copy)
    archive_path.chmod(0o400)
    manifest_copy.chmod(0o400)
    return archive_path, manifest_copy, manifest


def _json_files(directory: Path) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for path in directory.iterdir():
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 2 * 1024 * 1024:
            raise BrokerError("public_output_file_invalid")
        if path.suffix != ".json":
            raise BrokerError("unexpected_public_output_file")
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise BrokerError("public_output_json_invalid") from error
        if not isinstance(document, dict):
            raise BrokerError("public_output_document_invalid")
        def inspect(value: Any) -> None:
            if isinstance(value, dict):
                for key in value:
                    normalized_key = str(key).lower()
                    if normalized_key in FORBIDDEN_OUTPUT_KEYS or any(token in normalized_key for token in ("dsn", "password", "secret")):
                        raise BrokerError("private_evaluator_data_in_public_output")
                for nested in value.values():
                    inspect(nested)
            elif isinstance(value, list):
                for nested in value:
                    inspect(nested)
            elif isinstance(value, str):
                lowered = value.lower()
                admin_password = os.environ.get("M3_POSTGRES_ADMIN_PASSWORD", "")
                registry_token = os.environ.get("M3_EVALUATOR_REGISTRY_TOKEN", "")
                if (
                    "postgresql://" in lowered or "postgres://" in lowered
                    or "password=" in lowered or "secret=" in lowered
                    or "m3_postgres_dsn" in lowered or "m3_postgres_admin_dsn" in lowered
                    or "/private-logs" in lowered or "evaluator.stdout.raw" in lowered
                    or "evaluator.stderr.raw" in lowered
                    or (admin_password and admin_password in value)
                    or (registry_token and registry_token in value)
                ):
                    raise BrokerError("private_evaluator_data_in_public_output")
        inspect(document)
        result[path.name] = document
    return result


def _load_real_contract(root: Path, tier: str) -> tuple[dict[str, Any], dict[str, Any], str]:
    encoded = os.environ.get("M3_VALIDATED_CONTRACT_B64", "")
    if not encoded:
        raise BrokerError("validated_contract_missing")
    try:
        contract = json.loads(base64.b64decode(encoded, validate=True))
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise BrokerError("validated_contract_invalid") from error
    if not isinstance(contract, dict) or contract.get("authorized") is not True:
        raise BrokerError("validated_contract_not_authorized")
    if contract.get("tier") != tier:
        raise BrokerError("validated_contract_tier_mismatch")
    lock_path = root / "experiments" / "e007" / "evaluator" / "run-locks" / f"{tier}.json"
    try:
        lock_raw = lock_path.read_bytes()
        lock = json.loads(lock_raw)
    except (OSError, json.JSONDecodeError) as error:
        raise BrokerError("m3_run_lock_missing_or_invalid") from error
    try:
        validate_run_lock(lock)
    except Exception as error:
        raise BrokerError("m3_run_lock_invalid") from error
    lock_sha = hashlib.sha256(lock_raw).hexdigest()
    if (
        lock_sha != contract.get("run_lock_sha256")
        or lock.get("evaluator_image") != contract.get("evaluator_image")
        or lock.get("limits") != contract.get("limits")
    ):
        raise BrokerError("m3_run_lock_contract_mismatch")
    if lock["postgres_reference"].get("network_policy_id") != "m3-evaluator-internal-network-v1":
        raise BrokerError("run_lock_requires_internal_evaluator_network")
    image = lock["evaluator_image"]
    if not DIGEST_IMAGE.fullmatch(image):
        raise BrokerError("evaluator_image_must_be_digest_pinned")
    if not image.startswith("ghcr.io/"):
        raise BrokerError("evaluator_registry_not_allowed")
    if os.environ.get("M3_POSTGRES_SERVICE_IMAGE") != lock["postgres_reference"]["service_image"]:
        raise BrokerError("postgres_service_image_contract_mismatch")
    return contract, lock, image


def _manager(command: str, env: dict[str, str]) -> None:
    script = ROOT / "scripts" / "manage_m3_evaluator_internal_network.py"
    result = subprocess.run(
        [sys.executable, str(script), command],
        cwd=ROOT,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    if result.returncode != 0:
        raise BrokerError(f"internal_network_{command}_failed")


def _docker_host_env(source: dict[str, str]) -> dict[str, str]:
    return {
        key: source[key]
        for key in ("PATH", "HOME", "DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_TLS_VERIFY", "DOCKER_CERT_PATH")
        if key in source
    }


def _pull_digest_image(image: str, env: dict[str, str]) -> None:
    if not image.startswith("ghcr.io/"):
        raise BrokerError("evaluator_registry_not_allowed")
    token = env.get("M3_EVALUATOR_REGISTRY_TOKEN", "")
    username = env.get("M3_EVALUATOR_REGISTRY_USERNAME", "")
    if not token or not username:
        raise BrokerError("evaluator_registry_credentials_missing")
    with tempfile.TemporaryDirectory(prefix="m3-evaluator-docker-config-") as config_dir:
        auth_env = _docker_host_env(env)
        auth_env["DOCKER_CONFIG"] = config_dir
        login = subprocess.run(
            ["docker", "login", "ghcr.io", "--username", username, "--password-stdin"],
            cwd=ROOT,
            env=auth_env,
            input=token + "\n",
            text=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        if login.returncode != 0:
            raise BrokerError("evaluator_registry_auth_failed")
        try:
            pull = subprocess.run(
                ["docker", "pull", image],
                cwd=ROOT,
                env=auth_env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            if pull.returncode != 0:
                raise BrokerError("digest_pinned_evaluator_image_pull_failed")
        finally:
            logout = subprocess.run(
                ["docker", "logout", "ghcr.io"],
                cwd=ROOT,
                env=auth_env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            if logout.returncode != 0:
                raise BrokerError("evaluator_registry_logout_failed")




PRIVATE_EVIDENCE_MAGIC = b"M3PEV1\x00"
PRIVATE_EVIDENCE_HEADER_BYTES = len(PRIVATE_EVIDENCE_MAGIC) + 32 + 12
PRIVATE_EVIDENCE_MAX_BYTES = 12 * 1024 * 1024


def _private_evidence_metadata(path: Path) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file():
        raise BrokerError("private_evidence_output_missing")
    size = path.stat().st_size
    if size <= PRIVATE_EVIDENCE_HEADER_BYTES or size > PRIVATE_EVIDENCE_MAX_BYTES:
        raise BrokerError("private_evidence_output_size_invalid")
    payload = path.read_bytes()
    if not payload.startswith(PRIVATE_EVIDENCE_MAGIC):
        raise BrokerError("private_evidence_output_format_invalid")
    key_id_start = len(PRIVATE_EVIDENCE_MAGIC)
    key_id = payload[key_id_start:key_id_start + 32].hex()
    if not re.fullmatch(r"[a-f0-9]{64}", key_id):
        raise BrokerError("private_evidence_key_id_invalid")
    return {
        "sha256": hashlib.sha256(payload).hexdigest(),
        "size_bytes": size,
        "key_id": key_id,
    }


def _run_container(
    *,
    mode: str,
    image: str,
    provenance_image: str,
    output_dir: Path,
    agent_dir: Path | None,
    contract: dict[str, Any] | None,
    limits: dict[str, Any],
    env: dict[str, str],
    allow_local_image: bool = False,
    private_evidence_output_dir: Path | None = None,
    private_evidence_input_file: Path | None = None,
    qualification_source_archive: Path | None = None,
    qualification_source_manifest: Path | None = None,
) -> None:
    env["M3_EVALUATOR_IMAGE"] = provenance_image
    docker_host_env = _docker_host_env(env)
    needs_postgres = True
    manager_env = docker_host_env.copy()
    runtime_env = docker_host_env.copy()
    if needs_postgres:
        for key in ("M3_POSTGRES_SERVICE_CONTAINER", "M3_POSTGRES_SERVICE_IMAGE", "M3_EVALUATOR_DOCKER_NETWORK"):
            if key not in env:
                raise BrokerError("internal_network_service_identity_missing")
            manager_env[key] = env[key]
        if not env.get("M3_POSTGRES_ADMIN_PASSWORD"):
            raise BrokerError("postgres_admin_password_missing")
        for key in ("M3_POSTGRES_ADMIN_PASSWORD", "M3_POSTGRES_SERVICE_IMAGE", "M3_EVALUATOR_DOCKER_NETWORK"):
            runtime_env[key] = env[key]
    for key in (
        "M3_EVALUATOR_IMAGE", "M3_RUN_ID", "M3_RUN_ATTEMPT",
        "M3_GENERATOR_GIT_SHA", "M3_GATEWAY_REQUEST_ID",
        "M3_GATEWAY_SOURCE_ISSUE_NUMBER", "M3_TARGET_ISSUE_NUMBER",
    ):
        if key in env:
            runtime_env[key] = env[key]
    if contract is not None and "M3_VALIDATED_CONTRACT_B64" in env:
        runtime_env["M3_VALIDATED_CONTRACT_B64"] = env["M3_VALIDATED_CONTRACT_B64"]
    if any(key in env for key in ("M3_POSTGRES_DSN", "M3_POSTGRES_ADMIN_DSN", "M3_TEST_POSTGRES_DSN")):
        raise BrokerError("host_must_not_receive_postgres_dsn")

    raw_output_dir = Path(output_dir)
    if raw_output_dir.is_symlink():
        raise BrokerError("public_output_directory_not_empty_or_invalid")
    absolute_output_dir = Path(os.path.abspath(raw_output_dir))
    if absolute_output_dir != absolute_output_dir.resolve():
        raise BrokerError("public_output_directory_not_empty_or_invalid")
    output_dir = absolute_output_dir.resolve()
    if output_dir.exists() and any(output_dir.iterdir()):
        raise BrokerError("public_output_directory_not_empty_or_invalid")
    output_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name == "posix":
        output_dir.chmod(0o700)
    if agent_dir is not None:
        raw_agent_dir = Path(agent_dir)
        if raw_agent_dir.is_symlink() or not raw_agent_dir.is_dir():
            raise BrokerError("agent_artifact_directory_invalid")
        agent_dir = raw_agent_dir.resolve(strict=True)

    private_output = None
    if private_evidence_output_dir is not None:
        raw_private_output = Path(private_evidence_output_dir)
        if raw_private_output.is_symlink():
            raise BrokerError("private_evidence_output_directory_invalid")
        private_output = raw_private_output.resolve()
        if private_output.exists() and any(private_output.iterdir()):
            raise BrokerError("private_evidence_output_directory_not_empty")
        private_output.mkdir(parents=True, exist_ok=True, mode=0o700)
        if os.name == "posix":
            private_output.chmod(0o700)

    if bool(qualification_source_archive) != bool(qualification_source_manifest):
        raise BrokerError("qualification_source_mount_incomplete")
    if qualification_source_archive is not None and qualification_source_manifest is not None:
        for source_path in (qualification_source_archive, qualification_source_manifest):
            if source_path.is_symlink() or not source_path.is_file():
                raise BrokerError("qualification_source_mount_invalid")
        qualification_source_archive = qualification_source_archive.resolve(strict=True)
        qualification_source_manifest = qualification_source_manifest.resolve(strict=True)
        if qualification_source_archive.parent != qualification_source_manifest.parent:
            raise BrokerError("qualification_source_mount_directory_mismatch")

    private_input_tmp = None
    private_input_dir = None
    if private_evidence_input_file is not None:
        raw_input = Path(private_evidence_input_file)
        if raw_input.is_symlink() or not raw_input.is_file():
            raise BrokerError("private_evidence_input_file_invalid")
        metadata = _private_evidence_metadata(raw_input)
        if metadata["size_bytes"] > PRIVATE_EVIDENCE_MAX_BYTES:
            raise BrokerError("private_evidence_input_file_invalid")
        private_input_tmp = tempfile.TemporaryDirectory(prefix="m3-private-evidence-input-")
        private_input_dir = Path(private_input_tmp.name)
        copied_input = private_input_dir / "private-evidence.enc"
        shutil.copyfile(raw_input, copied_input)
        copied_input.chmod(0o400)

    uid = os.getuid() if hasattr(os, "getuid") else 10001
    gid = os.getgid() if hasattr(os, "getgid") else 10001
    network = env.get("M3_EVALUATOR_DOCKER_NETWORK", "") if needs_postgres else "none"
    if needs_postgres and not network:
        raise BrokerError("internal_network_service_identity_missing")
    docker = [
        "docker", "run", "--rm", "--pull=never",
        f"--network={network}",
        "--read-only", "--cap-drop=ALL",
        "--security-opt=no-new-privileges:true",
        "--pids-limit", str(limits["pids"]),
        "--memory", str(limits["memory"]),
        "--cpus", str(limits["cpus"]),
        "--user", f"{uid}:{gid}",
        "--tmpfs", f"/tmp:rw,noexec,nosuid,nodev,size=64m,uid={uid},gid={gid},mode=1777",
        "--tmpfs", f"/input:rw,noexec,nosuid,nodev,size=64m,uid={uid},gid={gid},mode=0700",
        "--tmpfs", f"/output:rw,noexec,nosuid,nodev,size=128m,uid={uid},gid={gid},mode=0700",
        "--tmpfs", f"/private-logs:rw,noexec,nosuid,nodev,size=256m,uid={uid},gid={gid},mode=0700",
        "--mount", f"type=bind,src={output_dir},dst=/public-output",
        "--env", "M3_EVALUATOR_CONTAINER=true",
        "--env", "M3_EVALUATOR_IMAGE",
    ]
    if needs_postgres:
        docker.extend([
            "--env", "M3_POSTGRES_ADMIN_PASSWORD",
            "--env", "M3_POSTGRES_SERVICE_IMAGE",
            "--env", "M3_EVALUATOR_DOCKER_NETWORK",
            "--env", "M3_EVALUATOR_NETWORK_POLICY=m3-evaluator-internal-network-v1",
            "--env", "M3_EVALUATOR_NETWORK_INTERFACE=eth0",
            "--env", "M3_EVALUATOR_DATABASE_CIDR=172.30.0.2/32",
        ])
    else:
        docker.extend(["--env", "M3_EVALUATOR_NETWORK_POLICY=none"])
    for key in (
        "M3_RUN_ID", "M3_RUN_ATTEMPT", "M3_GENERATOR_GIT_SHA",
        "M3_GATEWAY_REQUEST_ID", "M3_GATEWAY_SOURCE_ISSUE_NUMBER",
        "M3_TARGET_ISSUE_NUMBER",
    ):
        if key in env:
            docker.extend(["--env", key])
    if qualification_source_archive is not None and qualification_source_manifest is not None:
        docker.extend([
            "--mount", f"type=bind,src={qualification_source_archive.parent},dst=/qualification-source,readonly",
            "--env", "M3_QUALIFICATION_SOURCE_ARCHIVE_PATH=/qualification-source/online-retail.zip",
            "--env", "M3_QUALIFICATION_SOURCE_MANIFEST_PATH=/qualification-source/m3-qualification-source.json",
        ])
    if agent_dir is not None:
        docker.extend(["--mount", f"type=bind,src={agent_dir},dst=/agent-input,readonly"])
    if contract is not None:
        docker.extend(["--env", "M3_VALIDATED_CONTRACT_B64"])
    if private_output is not None:
        docker.extend([
            "--mount", f"type=bind,src={private_output},dst=/private-evidence-output",
        ])
    if private_input_dir is not None:
        docker.extend([
            "--mount", f"type=bind,src={private_input_dir},dst=/private-evidence-input,readonly",
        ])
    docker.extend([
        "--workdir", "/opt/m3-evaluator",
        image,
        "python", "scripts/m3_evaluator_container_wrapper.py",
        "--mode", mode,
    ])
    if contract is not None:
        docker.extend([
            "--preregistration-id", contract["preregistration_id"],
            "--tier", contract["tier"],
            "--cell-id", contract["cell_id"],
            "--sequence-index", str(contract["sequence_index"]),
        ])
    if agent_dir is not None:
        docker.extend(["--agent-artifact-dir", "/agent-input"])
    docker.extend(["--output-dir", "/public-output", "--private-log-dir", "/private-logs"])
    if private_output is not None:
        docker.extend(["--private-evidence-output-dir", "/private-evidence-output"])
    if private_input_dir is not None:
        docker.extend(["--private-evidence-input-file", "/private-evidence-input/private-evidence.enc"])

    try:
        if allow_local_image:
            inspect = subprocess.run(
                ["docker", "image", "inspect", image],
                cwd=ROOT, env=runtime_env, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, check=False,
            )
            if inspect.returncode != 0:
                raise BrokerError("local_evaluator_image_missing")
        else:
            if not DIGEST_IMAGE.fullmatch(image) or not image.startswith("ghcr.io/"):
                raise BrokerError("evaluator_image_must_be_digest_pinned")
            _pull_digest_image(image, env)
        if needs_postgres:
            _manager("prepare", manager_env)
        result = subprocess.run(
            docker,
            cwd=ROOT,
            env=runtime_env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        if result.returncode != 0:
            failure = output_dir / "failure.json"
            if failure.is_file() and not failure.is_symlink():
                try:
                    code = json.loads(failure.read_text(encoding="utf-8")).get("error_code")
                except (OSError, json.JSONDecodeError, AttributeError):
                    code = None
                if isinstance(code, str) and re.fullmatch(r"[a-zA-Z0-9_.:-]{1,120}", code):
                    raise BrokerError(f"evaluator_container_failed:{code}")
            raise BrokerError(
                f"evaluator_container_failed:failure_attestation_missing:docker_exit_{result.returncode}"
            )
    finally:
        if needs_postgres:
            _manager("cleanup", manager_env)
        if private_input_tmp is not None:
            private_input_tmp.cleanup()



def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("smoke", "preflight", "score", "hidden-oracle-preflight"), required=True)
    parser.add_argument("--tier", choices=("strong", "medium", "weak"))
    parser.add_argument("--agent-artifact-dir", type=Path)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--image")
    parser.add_argument("--image-digest")
    parser.add_argument("--allow-local-image", action="store_true")
    parser.add_argument("--private-evidence-output-dir", type=Path)
    parser.add_argument("--private-evidence-input-file", type=Path)
    args = parser.parse_args(argv)
    env = os.environ.copy()
    if any(key in env for key in ("M3_POSTGRES_DSN", "M3_POSTGRES_ADMIN_DSN", "M3_TEST_POSTGRES_DSN")):
        raise BrokerError("host_must_not_receive_postgres_dsn")

    contract = lock = None
    private_output = args.private_evidence_output_dir
    private_input = args.private_evidence_input_file
    if args.mode == "smoke":
        image = args.image or env.get("M3_EVALUATOR_IMAGE", "")
        if not image:
            raise BrokerError("smoke_evaluator_image_missing")
        if args.agent_artifact_dir is None:
            raise BrokerError("agent_artifact_directory_required")
        if args.allow_local_image is False and args.image_digest:
            raise BrokerError("image_digest_not_supported_for_smoke")
        provenance_image = image
        limits = {"cpus": "1.0", "memory": "1g", "pids": 64}
    elif args.mode in ("preflight", "score"):
        if args.allow_local_image or args.image or args.image_digest or private_output or private_input:
            raise BrokerError("real_cohort_image_or_private_evidence_override_not_allowed")
        if not args.tier:
            raise BrokerError("m3_tier_required")
        contract, lock, image = _load_real_contract(ROOT, args.tier)
        provenance_image = image
        limits = lock["limits"]
        if args.agent_artifact_dir is None and args.mode == "score":
            raise BrokerError("agent_artifact_directory_required")
    elif args.mode == "hidden-oracle-preflight":
        image = args.image or env.get("M3_EVALUATOR_IMAGE", "")
        if not image or private_output is not None or private_input is not None or args.agent_artifact_dir is not None:
            raise BrokerError("hidden_oracle_preflight_arguments_invalid")
        provenance_image = args.image_digest or image
        if not DIGEST_IMAGE.fullmatch(provenance_image):
            raise BrokerError("evaluator_image_provenance_digest_required")
        if args.allow_local_image:
            if not args.image_digest:
                raise BrokerError("local_evaluator_image_digest_required")
        elif not image.startswith("ghcr.io/") or image != provenance_image:
            raise BrokerError("evaluator_image_must_be_digest_pinned")
        limits = {"cpus": "1.0", "memory": "1g", "pids": 64}

    qualification_source_tmp: tempfile.TemporaryDirectory[str] | None = None
    qualification_source_archive: Path | None = None
    qualification_source_manifest: Path | None = None
    qualification_source_info: dict[str, Any] | None = None
    try:
        if args.mode != "smoke":
            qualification_source_tmp = tempfile.TemporaryDirectory(prefix="m3-qualification-source-")
            qualification_source_archive, qualification_source_manifest, qualification_source_info = (
                _download_qualification_source(Path(qualification_source_tmp.name))
            )
        _run_container(
            mode=args.mode,
            image=image,
            provenance_image=provenance_image,
            output_dir=args.output_dir,
            agent_dir=args.agent_artifact_dir,
            contract=contract,
            limits=limits,
            env=env,
            allow_local_image=(args.allow_local_image or args.mode == "smoke"),
            private_evidence_output_dir=private_output,
            private_evidence_input_file=private_input,
            qualification_source_archive=qualification_source_archive,
            qualification_source_manifest=qualification_source_manifest,
        )
        documents = _json_files(args.output_dir.resolve())
        schema_dir = ROOT / "experiments" / "e007" / "evaluator"
        if args.mode == "hidden-oracle-preflight":
            validate_document(args.output_dir.resolve() / "attestation.json", schema_dir / "hidden-oracle-attestation.schema.json")
        expected = (
            {"attestation.json", "score.json"} if args.mode == "smoke"
            else {"attestation.json", "preflight.json"} if args.mode in ("preflight", "hidden-oracle-preflight")
            else None
        )
        if expected is not None and set(documents) != expected:
            raise BrokerError("public_output_entries_invalid")
        attestation = documents["attestation.json"] if args.mode == "hidden-oracle-preflight" else None
        if args.mode == "hidden-oracle-preflight":
            preflight = documents["preflight.json"]
            expected_qualification_sha = qualification_source_info["expected_dataset_sha256"]
            expected_qualification_revision = qualification_source_info["dataset_revision"]
            if (
                attestation.get("mode") != "hidden_oracle_preflight"
                or attestation.get("status") != "hidden_oracle_preflight_passed"
                or attestation.get("evaluator_image_digest") != provenance_image
                or attestation.get("postgres_service_image") != env.get("M3_POSTGRES_SERVICE_IMAGE")
                or attestation.get("gateway_request_id") != env.get("M3_GATEWAY_REQUEST_ID")
                or attestation.get("gateway_source_issue_number") != env.get("M3_GATEWAY_SOURCE_ISSUE_NUMBER")
                or not _hidden_oracle_target_issue_matches(attestation, env)
                or attestation.get("private_fixture_exported") is not False
                or attestation.get("private_seed_exported") is not False
                or attestation.get("raw_trace_exported") is not False
                or attestation.get("database_connected") is not True
                or attestation.get("reference_digest_verified") is not True
                or attestation.get("evaluator_role_read_only") is not True
                or attestation.get("outbound_egress_blocked") is not True
                or attestation.get("qualification_eligible") is not False
                or attestation.get("qualification_dataset_loaded") is not True
                or attestation.get("qualification_dataset_eligible") is not True
                or attestation.get("qualification_dataset_revision") != expected_qualification_revision
                or attestation.get("qualification_schema_revision") != "m3-qualification-postgres-v1"
                or attestation.get("qualification_dataset_sha256") != expected_qualification_sha
                or attestation.get("qualification_store_digest_verified") is not True
                or not re.fullmatch(r"[a-f0-9]{64}", str(attestation.get("qualification_store_content_sha256", "")))
                or attestation.get("qualification_store_read_only") is not True
                or preflight.get("qualification_dataset_loaded") is not True
                or preflight.get("qualification_dataset_eligible") is not True
                or preflight.get("qualification_dataset_revision") != expected_qualification_revision
                or preflight.get("qualification_schema_revision") != "m3-qualification-postgres-v1"
                or preflight.get("qualification_dataset_sha256") != expected_qualification_sha
                or preflight.get("qualification_store_digest_verified") is not True
                or preflight.get("qualification_store_content_sha256") != attestation.get("qualification_store_content_sha256")
                or preflight.get("qualification_store_read_only") is not True
                or attestation.get("execution_allowed") is not False
                or attestation.get("model_or_cohort_dispatched") is not False
                or attestation.get("no_apply") is not True
                or preflight.get("dataset_sha256") != attestation.get("dataset_sha256")
                or preflight.get("seed_sha256") != attestation.get("seed_sha256")
                or preflight.get("raw_trace_sha256") != attestation.get("raw_trace_sha256")
                or preflight.get("database_connected") is not True
                or preflight.get("reference_digest_verified") is not True
                or preflight.get("qualification_eligible") is not False
                or preflight.get("execution_allowed") is not False
                or preflight.get("model_or_cohort_dispatched") is not False
                or preflight.get("no_apply") is not True
            ):
                raise BrokerError("hidden_oracle_public_attestation_invalid")
        if args.mode == "preflight":
            preflight = documents["preflight.json"]
            attestation = documents["attestation.json"]
            expected_qualification_sha = qualification_source_info["expected_dataset_sha256"]
            expected_qualification_revision = qualification_source_info["dataset_revision"]
            if (
                preflight.get("execution_allowed") is not True
                or preflight.get("qualification_eligible") is not True
                or preflight.get("qualification_dataset_loaded") is not True
                or preflight.get("qualification_dataset_eligible") is not True
                or preflight.get("qualification_dataset_revision") != expected_qualification_revision
                or preflight.get("qualification_schema_revision") != "m3-qualification-postgres-v1"
                or preflight.get("qualification_dataset_sha256") != expected_qualification_sha
                or preflight.get("qualification_store_digest_verified") is not True
                or preflight.get("qualification_store_content_sha256") != attestation.get("qualification_store_content_sha256")
                or preflight.get("qualification_store_read_only") is not True
                or preflight.get("dataset_sha256") != contract["dataset_sha256"]
                or preflight.get("model_or_cohort_dispatched") is not False
                or attestation.get("qualification_eligible") is not True
                or attestation.get("qualification_dataset_loaded") is not True
                or attestation.get("qualification_dataset_eligible") is not True
                or attestation.get("qualification_dataset_revision") != expected_qualification_revision
                or attestation.get("qualification_schema_revision") != "m3-qualification-postgres-v1"
                or attestation.get("qualification_dataset_sha256") != expected_qualification_sha
                or not re.fullmatch(r"[a-f0-9]{64}", str(attestation.get("qualification_store_content_sha256", "")))
                or attestation.get("qualification_store_digest_verified") is not True
                or attestation.get("qualification_store_read_only") is not True
                or attestation.get("dataset_sha256") != contract["dataset_sha256"]
                or attestation.get("model_or_cohort_dispatched") is not False
                or attestation.get("outbound_egress_blocked") is not True
            ):
                raise BrokerError("m3_execution_not_authorized")
        if args.mode == "smoke":
            score = documents["score.json"]
            attestation = documents["attestation.json"]
            if (
                score.get("passed") is not True
                or score.get("evaluator_sandbox", {}).get("outbound_network_blocked") is not True
                or score.get("agent_sandbox", {}).get("outbound_network_blocked") is not True
                or attestation.get("qualification_eligible") is not False
                or attestation.get("model_or_cohort_dispatched") is not False
                or attestation.get("outbound_egress_blocked") is not True
            ):
                raise BrokerError("synthetic_evaluator_attestation_invalid")
        if args.mode == "score":
            names = set(documents)
            score_files = {name for name in names if name.startswith("score-") and name.endswith(".json")}
            if "attestation.json" not in names or "evidence.json" not in names:
                raise BrokerError("public_score_evidence_missing")
            expected_score_files = {
                f"score-{contract['task_id']}-{contract['tier']}-{repetition:02d}.json"
                for repetition in range(1, contract["repetitions"] + 1)
            }
            allowed_names = {"attestation.json", "evidence.json"} | expected_score_files
            if (
                "failures.json" in names or "failure.json" in names
                or score_files != expected_score_files
                or names != allowed_names
            ):
                raise BrokerError("public_score_files_incomplete")
            attestation = documents["attestation.json"]
            if (
                attestation.get("status") != "scoring_completed"
                or attestation.get("completed_trials") != contract["repetitions"]
                or attestation.get("dataset_sha256") != contract["dataset_sha256"]
                or attestation.get("qualification_eligible") is not True
                or attestation.get("qualification_dataset_loaded") is not True
                or attestation.get("qualification_dataset_eligible") is not True
                or attestation.get("qualification_dataset_revision") != qualification_source_info["dataset_revision"]
                or attestation.get("qualification_schema_revision") != "m3-qualification-postgres-v1"
                or attestation.get("qualification_dataset_sha256") != qualification_source_info["expected_dataset_sha256"]
                or not re.fullmatch(r"[a-f0-9]{64}", str(attestation.get("qualification_store_content_sha256", "")))
                or attestation.get("qualification_store_digest_verified") is not True
                or attestation.get("qualification_store_read_only") is not True
                or attestation.get("model_or_cohort_dispatched") is not True
                or attestation.get("outbound_egress_blocked") is not True
                or attestation.get("evaluator_sandbox", {}).get("outbound_network_blocked") is not True
            ):
                raise BrokerError("public_score_attestation_invalid")
            for name in sorted(expected_score_files):
                if documents[name].get("agent_sandbox", {}).get("outbound_network_blocked") is not True:
                    raise BrokerError("agent_sandbox_attestation_invalid")
        summary = {
            "status": "success",
            "mode": args.mode,
            "output_files": sorted(documents),
            "output_sha256": {
                name: hashlib.sha256((args.output_dir.resolve() / name).read_bytes()).hexdigest()
                for name in sorted(documents)
            },
        }
        print(json.dumps(summary, sort_keys=True))
        return 0
    except BrokerError as error:
        print(f"M3_EVALUATOR_BROKER_FAILED: {error}", file=sys.stderr)
        return 2
    finally:
        if qualification_source_tmp is not None:
            qualification_source_tmp.cleanup()

if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except BrokerError as error:
        print(f"M3_EVALUATOR_BROKER_FAILED: {error}", file=sys.stderr)
        raise SystemExit(2)
    except Exception:
        print("M3_EVALUATOR_BROKER_FAILED: broker_unhandled_error", file=sys.stderr)
        raise SystemExit(2)
