"""Initialize a separate development-only M4 controller identity and workspace."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from controller_issuer import create_key, stage_candidate
from controller_runtime import canonical, write_default_config


def setup(root: str, *, operator_uid: int, writer_uid: int, enable_development_apply: bool = False) -> dict:
    controller_uid = os.geteuid()
    if len({controller_uid, operator_uid, writer_uid}) != 3:
        raise ValueError("controller, operator, and writer UIDs must be distinct")
    base = Path(root)
    if base.exists() or base.is_symlink():
        raise ValueError("controller root must be a new path")
    base.mkdir(parents=True, mode=0o711)
    os.chmod(base, 0o711)
    candidates = base / "candidates"
    state = base / "state"
    sockets = base / "socket"
    candidates.mkdir(mode=0o700)
    state.mkdir(mode=0o700)
    sockets.mkdir(mode=0o755)
    key_path = base / "attestor.key"
    create_key(str(key_path))
    config_path = base / "controller.json"
    config = write_default_config(
        str(config_path),
        socket_path=str(sockets / "controller.sock"),
        database_path=str(state / "controller.sqlite"),
        candidate_root=str(candidates),
        key_path=str(key_path),
        operator_uid=operator_uid,
        writer_uid=writer_uid,
    )
    stage_candidate(str(candidates), controller_uid=controller_uid)
    if enable_development_apply:
        config["enabled"] = True
        fd = os.open(config_path, os.O_WRONLY | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(canonical(config) + b"\n")
            stream.flush()
            os.fsync(stream.fileno())
    return {
        "controller_uid": controller_uid,
        "operator_uid": operator_uid,
        "writer_uid": writer_uid,
        "enabled": config["enabled"],
        "target_environment": "development",
        "target_id": "dev-catalog",
        "config_path": str(config_path),
        "socket_path": config["socket_path"],
        "candidate_revision": stage_candidate.__name__ if False else None,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True)
    parser.add_argument("--operator-uid", type=int, required=True)
    parser.add_argument("--writer-uid", type=int, required=True)
    parser.add_argument("--enable-development-apply", action="store_true")
    args = parser.parse_args()
    result = setup(
        args.root, operator_uid=args.operator_uid, writer_uid=args.writer_uid,
        enable_development_apply=args.enable_development_apply,
    )
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
