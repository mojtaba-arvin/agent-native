# Task Gate workflow recovery

Issue #420 records a malformed `researchMatch` branch introduced during the body-first Task ID migration. This repair restores the normal trusted `pull_request_target` workflow and adds a one-PR, read-only recovery job so the repository-required `gate` check can pass without changing branch protection.

The recovery workflow is restricted to PR #423, checks the exact PR head and every commit subject, reads the referenced research issue through a read-only token, checks out only the trusted base branch, and executes the base revision's `scripts/task_gate.py`. It never checks out or executes PR code and has no secret or write permission. Future PRs use the repaired normal workflow.
