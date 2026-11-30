"""Rate-limit-independent discovery of immutable T16 evidence release assets."""

from __future__ import annotations

import re
import subprocess
from collections.abc import Callable
from urllib.parse import quote

_RUN_ID = re.compile(r"[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}")
_REPOSITORY = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
_SHA = re.compile(r"[0-9a-f]{40}")


def evidence_asset_url(
    repository: str,
    expected_sha: str,
    run_git: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> str:
    """Return the newest evidence asset URL whose immutable tag targets expected_sha."""
    if not _REPOSITORY.fullmatch(repository):
        raise ValueError("invalid repository identity")
    if not _SHA.fullmatch(expected_sha):
        raise ValueError("expected source SHA must be a full lowercase Git SHA")

    try:
        listed = run_git(
            [
                "git",
                "ls-remote",
                "--tags",
                f"https://github.com/{repository}.git",
                "refs/tags/t16-run-*",
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=60,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise RuntimeError(f"could not list public T16 evidence tags: {error}") from error

    # Annotated tags expose both the tag-object ref and a peeled ^{} commit ref.
    # Prefer the peeled commit so the evidence is bound to the commit, not tag object.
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
