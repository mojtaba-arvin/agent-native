"""Rate-limit-independent discovery of immutable T16 evidence release assets."""

from __future__ import annotations

import re
import subprocess
import time
from collections.abc import Callable
from urllib.parse import quote

_RUN_ID = re.compile(r"[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}")
_REPOSITORY = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
_SHA = re.compile(r"[0-9a-f]{40}")
_GIT_ATTEMPTS = 3


def evidence_asset_url(
    repository: str,
    expected_sha: str,
    run_git: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    sleep: Callable[[float], None] = time.sleep,
) -> str:
    """Return the newest evidence asset URL whose immutable tag targets expected_sha."""
    if not _REPOSITORY.fullmatch(repository):
        raise ValueError("invalid repository identity")
    if not _SHA.fullmatch(expected_sha):
        raise ValueError("expected source SHA must be a full lowercase Git SHA")

    command = [
        "git",
        "ls-remote",
        "--tags",
        f"https://github.com/{repository}.git",
        "refs/tags/t16-run-*",
    ]
    listed = None
    last_error: OSError | subprocess.SubprocessError | None = None
    for attempt in range(_GIT_ATTEMPTS):
        try:
            listed = run_git(
                command,
                check=True,
                capture_output=True,
                text=True,
                timeout=60,
            )
            break
        except (OSError, subprocess.SubprocessError) as error:
            last_error = error
            if attempt + 1 < _GIT_ATTEMPTS:
                sleep(0.25 * (2**attempt))

    if listed is None:
        assert last_error is not None
        raise RuntimeError(
            f"could not list public T16 evidence tags after {_GIT_ATTEMPTS} attempts: {last_error}"
        ) from last_error

    # ls-remote returns the complete matching ref set in one response; there is
    # no REST release-list pagination or unauthenticated API request. Annotated
    # tags expose both tag-object and peeled commit refs; prefer the peeled SHA.
    tag_targets: dict[str, tuple[str, bool]] = {}
    for line in listed.stdout.splitlines():
        object_sha, separator, ref = line.partition("\t")
        if not separator or not _SHA.fullmatch(object_sha):
            continue
        peeled = ref.endswith("^{}")
        tag = ref[:-3] if peeled else ref
        prefix = "refs/tags/t16-run-"
        if not tag.startswith(prefix):
            continue
        run_id = tag[len(prefix):]
        if not _RUN_ID.fullmatch(run_id):
            continue
        previous = tag_targets.get(tag)
        if previous is None or peeled:
            tag_targets[tag] = (object_sha, peeled)

    matching_runs = [
        tag.removeprefix("refs/tags/t16-run-")
        for tag, (target_sha, _peeled) in tag_targets.items()
        if target_sha == expected_sha
    ]
    if not matching_runs:
        raise LookupError(f"no T16 evidence tag is bound to PR head {expected_sha}")

    run_id = max(matching_runs)
    tag = f"t16-run-{run_id}"
    asset_name = f"t16-evidence-{run_id}.tar.gz"
    return (
        f"https://github.com/{repository}/releases/download/"
        f"{quote(tag, safe='')}/{quote(asset_name, safe='')}"
    )
