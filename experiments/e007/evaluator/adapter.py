"""Fail-closed OCI evaluator adapter; no oracle implementation is included."""
from __future__ import annotations
import argparse, hashlib, json, os, re, stat, subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

try:
    from .boundary import verify_evaluator_boundary
except ImportError:  # direct script execution
    from boundary import verify_evaluator_boundary

class AdapterError(ValueError): pass
DIGEST_IMAGE=re.compile(r"^[A-Za-z0-9./:_-]+@sha256:[a-f0-9]{64}$")
@dataclass(frozen=True)
class SandboxLimits:
    cpus: float=2.0
    memory: str="4g"
    pids: int=128
    wall_seconds: int=900

def validate_run_lock(lock: dict[str,Any]):
    required={"schema_version","provider","model_id","model_revision","tool_policy_sha256","tool_catalog_version","context_limit","agent_image","evaluator_image","corpus_sha256","trace_schema_sha256","postgres_reference","evaluator_command","randomization_seed","repetitions","limits"}
    if not isinstance(lock,dict) or set(lock)!=required: raise AdapterError("run_lock_fields_invalid")
    if lock["schema_version"]!=2: raise AdapterError("unsupported_run_lock")
    for field in ("agent_image","evaluator_image"):
        if not isinstance(lock[field],str) or not DIGEST_IMAGE.fullmatch(lock[field]): raise AdapterError(f"{field}_must_be_digest_pinned")
    for field in ("provider","model_id","model_revision","tool_catalog_version"):
        if not isinstance(lock[field],str) or not lock[field].strip(): raise AdapterError(f"{field}_must_be_exact")
    if not isinstance(lock["tool_policy_sha256"],str) or not re.fullmatch(r"[a-f0-9]{64}",lock["tool_policy_sha256"]): raise AdapterError("tool_policy_sha256_invalid")
    if type(lock["context_limit"]) is not int or lock["context_limit"]<1: raise AdapterError("context_limit_invalid")
    for field in ("corpus_sha256","trace_schema_sha256"):
        if not isinstance(lock[field],str) or not re.fullmatch(r"[a-f0-9]{64}",lock[field]): raise AdapterError(f"{field}_invalid")
    reference=lock["postgres_reference"]
    reference_fields={"connection_secret_env","evaluator_role","schema","manifest_table","schema_revision","dataset_revision","dataset_sha256","require_tls"}
    if not isinstance(reference,dict) or set(reference)!=reference_fields: raise AdapterError("postgres_reference_fields_invalid")
    if not isinstance(reference["connection_secret_env"],str) or not re.fullmatch(r"[A-Z][A-Z0-9_]{2,127}",reference["connection_secret_env"]): raise AdapterError("postgres_secret_env_name_invalid")
    if not isinstance(reference["evaluator_role"],str) or not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}",reference["evaluator_role"]): raise AdapterError("postgres_evaluator_role_invalid")
    for field in ("schema","manifest_table"):
        if not isinstance(reference[field],str) or not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}",reference[field]): raise AdapterError(f"postgres_{field}_invalid")
    for field in ("schema_revision","dataset_revision"):
        if not isinstance(reference[field],str) or not reference[field].strip(): raise AdapterError(f"postgres_{field}_invalid")
    if not isinstance(reference["dataset_sha256"],str) or not re.fullmatch(r"[a-f0-9]{64}",reference["dataset_sha256"]): raise AdapterError("postgres_dataset_sha256_invalid")
    if reference["require_tls"] is not True: raise AdapterError("postgres_tls_required")
    if type(lock["randomization_seed"]) is not int or lock["randomization_seed"]<0: raise AdapterError("randomization_seed_invalid")
    if type(lock["repetitions"]) is not int or lock["repetitions"]<1: raise AdapterError("repetitions_invalid")
    limits=lock["limits"]
    if not isinstance(limits,dict) or set(limits)!={"cpus","memory","pids","wall_seconds"}: raise AdapterError("limits_fields_invalid")
    if isinstance(limits["cpus"],bool) or not isinstance(limits["cpus"],(int,float)) or limits["cpus"]<=0: raise AdapterError("limits_cpus_invalid")
    if not isinstance(limits["memory"],str) or not re.fullmatch(r"[1-9][0-9]*[mMgG]",limits["memory"]): raise AdapterError("limits_memory_invalid")
    if type(limits["pids"]) is not int or limits["pids"]<1 or type(limits["wall_seconds"]) is not int or limits["wall_seconds"]<1: raise AdapterError("limits_resource_invalid")
    if not isinstance(lock["evaluator_command"],list) or not lock["evaluator_command"] or any(not isinstance(x,str) or not x for x in lock["evaluator_command"]): raise AdapterError("evaluator_command_must_be_argv")

def build_evaluator_command(*,image:str,workspace:Path,candidate:Path,oracle:Path,output:Path,command:list[str],limits:SandboxLimits=SandboxLimits()):
    if not DIGEST_IMAGE.fullmatch(image): raise AdapterError("evaluator_image_must_be_digest_pinned")
    if candidate.is_symlink() or oracle.is_symlink(): raise AdapterError("candidate_and_oracle_must_not_be_symlinks")
    try:
        verify_evaluator_boundary(workspace, candidate, oracle)
    except ValueError as error:
        raise AdapterError("evaluator_boundary_rejected") from error
    candidate=candidate.resolve(strict=True); oracle=oracle.resolve(strict=True)
    if not candidate.is_file() or not oracle.is_file(): raise AdapterError("candidate_and_oracle_must_be_regular_files")
    cs,os_=candidate.stat(),oracle.stat()
    if candidate==oracle or (cs.st_dev,cs.st_ino)==(os_.st_dev,os_.st_ino): raise AdapterError("candidate_and_oracle_must_be_distinct")
    if limits.cpus<=0 or limits.pids<1 or limits.wall_seconds<1: raise AdapterError("sandbox_limits_invalid")
    output=output.absolute(); output.mkdir(parents=True,exist_ok=True)
    return ["docker","run","--rm","--pull=never","--network=none","--read-only","--cap-drop=ALL","--security-opt=no-new-privileges:true","--pids-limit",str(limits.pids),"--memory",limits.memory,"--cpus",str(limits.cpus),"--tmpfs","/tmp:rw,noexec,nosuid,nodev,size=64m","--mount",f"type=bind,src={candidate},dst=/input/candidate,readonly","--mount",f"type=bind,src={oracle},dst=/evaluator/oracle,readonly","--mount",f"type=bind,src={output},dst=/output","--workdir","/output",image,*command]

def classify_trial_failure(*, agent_exit:int|None=None, agent_timed_out:bool=False, sandbox_ok:bool=True, evaluator_exit:int|None=None, evaluator_timed_out:bool=False):
    """Keep agent, sandbox, and evaluator failures mutually distinguishable."""
    if not sandbox_ok: return "sandbox_failure"
    if evaluator_timed_out: return "evaluator_timeout"
    if evaluator_exit is None: return "evaluator_not_started"
    if evaluator_exit != 0: return "evaluator_failure"
    if agent_timed_out: return "agent_timeout"
    if agent_exit is None or agent_exit != 0: return "agent_failure"
    return "completed"

def classify_evaluator_exit(return_code:int|None,*,timed_out:bool=False):
    if timed_out:return "evaluator_timeout"
    if return_code is None:return "evaluator_not_started"
    return "evaluator_passed" if return_code==0 else "evaluator_failed"

def _private_log_digest(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def run_evaluator(command:list[str],*,timeout:int,private_log_dir:Path):
    """Run evaluator while retaining raw logs privately and never returning their contents."""
    if timeout<1: raise AdapterError("timeout_must_be_positive")
    private_log_dir = Path(private_log_dir)
    absolute_path = Path(os.path.abspath(private_log_dir))
    resolved_path = private_log_dir.resolve()
    if absolute_path != resolved_path: raise AdapterError("private_log_dir_must_not_traverse_symlink")
    private_log_dir = resolved_path
    if not private_log_dir.exists():
        private_log_dir.mkdir(parents=True,mode=0o700)
        if os.name == "posix": os.chmod(private_log_dir,0o700)
    if private_log_dir.is_symlink() or not private_log_dir.is_dir():
        raise AdapterError("private_log_dir_must_be_directory")
    if os.name == "posix":
        metadata = private_log_dir.stat()
        if metadata.st_uid != os.geteuid() or stat.S_IMODE(metadata.st_mode) != 0o700:
            raise AdapterError("private_log_dir_must_be_owner_only_0700")
    if any(private_log_dir.iterdir()):
        raise AdapterError("private_log_dir_must_be_empty")
    stdout_path = private_log_dir / "evaluator.stdout.raw"
    stderr_path = private_log_dir / "evaluator.stderr.raw"
    status = "evaluator_not_started"
    code = None
    try:
        with stdout_path.open("xb") as stdout_file, stderr_path.open("xb") as stderr_file:
            if os.name == "posix":
                os.chmod(stdout_path,0o600)
                os.chmod(stderr_path,0o600)
            try:
                process = subprocess.run(
                    command,stdout=stdout_file,stderr=stderr_file,
                    timeout=timeout,check=False,
                )
                code = process.returncode
                status = classify_evaluator_exit(code)
            except subprocess.TimeoutExpired:
                status = classify_evaluator_exit(None,timed_out=True)
            except OSError:
                status = "evaluator_not_started"
            stdout_file.flush()
            stderr_file.flush()
    except FileExistsError as error:
        raise AdapterError("private_log_evidence_already_exists") from error
    stdout_hash, stdout_bytes = _private_log_digest(stdout_path)
    stderr_hash, stderr_bytes = _private_log_digest(stderr_path)
    return {
        "status":status,
        "return_code":code,
        "stdout_sha256":stdout_hash,
        "stderr_sha256":stderr_hash,
        "stdout_bytes":stdout_bytes,
        "stderr_bytes":stderr_bytes,
        "stdout_evidence":"evaluator.stdout.raw",
        "stderr_evidence":"evaluator.stderr.raw",
    }

def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument("--lock",type=Path,required=True); p.add_argument("--workspace",type=Path,required=True); p.add_argument("--candidate",type=Path,required=True); p.add_argument("--oracle",type=Path,required=True); p.add_argument("--output",type=Path,required=True); p.add_argument("--private-log-dir",type=Path); p.add_argument("--execute",action="store_true"); a=p.parse_args()
    lock=json.loads(a.lock.read_text(encoding="utf-8")); validate_run_lock(lock)
    command=build_evaluator_command(image=lock["evaluator_image"],workspace=a.workspace,candidate=a.candidate,oracle=a.oracle,output=a.output,command=lock["evaluator_command"],limits=SandboxLimits(**lock["limits"]))
    if not a.execute: print(json.dumps({"status":"prepared_not_executed","argv":command},indent=2)); return
    if a.private_log_dir is None: raise AdapterError("private_log_dir_required_for_execution")
    workspace = a.workspace.resolve(strict=True)
    output = a.output.resolve()
    raw_private_logs = Path(os.path.abspath(a.private_log_dir))
    private_logs = a.private_log_dir.resolve()
    if raw_private_logs != private_logs: raise AdapterError("private_log_dir_must_not_traverse_symlink")
    if (private_logs == workspace or workspace in private_logs.parents or private_logs in workspace.parents or private_logs == output or output in private_logs.parents or private_logs in output.parents):
        raise AdapterError("private_log_dir_must_be_outside_workspace_and_output")
    result=run_evaluator(command,timeout=lock["limits"]["wall_seconds"],private_log_dir=private_logs); print(json.dumps(result,indent=2))
    if result["status"]!="evaluator_passed": raise SystemExit(1)
if __name__=="__main__": main()
