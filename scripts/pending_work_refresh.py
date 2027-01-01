from __future__ import annotations


def should_refresh_pending_work(event_name: str, ref: str, default_branch: str) -> bool:
    """Return whether an event should refresh the machine-maintained pending-work Issue."""
    if event_name == "workflow_dispatch":
        return True
    if event_name != "push" or not default_branch:
        return False
    if not ref.startswith("refs/heads/"):
        return False
    branch = ref.removeprefix("refs/heads/")
    return branch == default_branch or "issue-" in branch
