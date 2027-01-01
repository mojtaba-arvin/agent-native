# Commit identity and attribution policy

For maintainer-directed AI-assisted implementation, use Git author `Mojtaba Arvin <m.arvin@live.com>` only after confirming this exact email is verified and associated with the maintainer's GitHub account. Do not use model, assistant, AI-agent, Copilot, Claude, Cursor, Codex, Gemini, generic agent, or bot identities as the author. Do not add bot/AI `Co-authored-by` trailers.

Include `<!-- maintainer-directed-ai-work -->` in the PR body for owner-authorized AI-assisted work. This machine-readable marker requires at least one commit whose GitHub-associated author is `mojtaba-arvin` and validates every commit attributed to that account against the exact maintainer name/email; other human contributor identities remain unchanged. Disclose AI assistance in the PR description; the marker does not claim the maintainer personally typed every line.

Preserve every real human contributor's original author name/email. Never relabel another person as the maintainer and never rewrite historical commits.

## Commit author, committer, and automation

Git commit author and committer are separate fields. The author is contribution attribution; the committer records who created the commit object. GitHub's `web-flow` committer is not the author and is not, by itself, a bot-author violation. The repository history includes a maintainer-authored commit with `web-flow` as its committer; this is observed repository evidence, not a reason to rewrite its attribution.

For generic automated commits, the only allowlisted identities are `github-actions[bot]` and `dependabot[bot]`. A bot-authored or bot-committed PR commit is rejected unless the PR has the explicit `allow-automation-commits` label and GitHub's commit API identifies the same allowlisted bot login and account type `Bot` as both author and committer, with matching non-empty Git author/committer names and emails. A human author with a bot committer, a bot author with a human committer, mismatched identities, any other bot account, and bot/AI co-author trailers are rejected.

The `AUTO_LOGINS` literal in `scripts/check_commit_identity.py` also contains the exact Gateway App login solely as a static discovery signal for the GH-020 preflight. `approved_automation()` explicitly excludes that login, so it cannot use the generic bot-commit path; only `approved_gateway_branch_update()` can accept it after validating the exact GH-020 commit provenance described below. Keep the Gateway login in this literal so the Gateway's fail-closed static policy reader can discover the documented exception, and keep the per-PR label plus strict local validation mandatory. Never add another identity to `AUTO_LOGINS` unless a corresponding narrow validator path independently enforces its complete provenance; the literal alone must never grant acceptance.

A separate, narrowly scoped exception exists only for the registered Gateway GH-020 PR branch-update operation. It accepts only the exact `mojtaba-repository-automation[bot]` account (ID `365439602`) as author with its exact GitHub noreply email, `web-flow` as committer, exactly two ordered parents, matching PR head/base refs, and GitHub's actual generated subject format: `Merge branch '<base-ref>' into <head-ref>` (the destination ref is unquoted). For each Gateway update commit in a PR's commit chain, the first parent must be the immediately preceding PR commit and the second parent must be an ancestor of the current live base; the validator reads the base's commit history (bounded to 1,000 commits) to verify historical second parents. This permits repeated, sequential GH-020 branch refreshes while rejecting unrelated or stale parent chains. It additionally requires both the maintainer-directed AI marker and the per-PR `allow-automation-commits` label. The exception does not authorize Gateway-authored implementation commits, arbitrary bot commits, or any other message/parent/ref shape. The validator checks this exact provenance shape; the label alone is never sufficient.

The label is an explicit per-PR approval signal, not proof of execution provenance. Git metadata and labels alone cannot prove that a workflow generated a commit or who applied the label. Apply the exception only after independently confirming the exact commit came from the corresponding GitHub Actions workflow or Dependabot operation. Do not use the exception for agent-written implementation. If stronger machine-verifiable provenance is required, add a workflow-specific trusted attestation before expanding this allowlist.

## Local convenience and enforcement

Convenience defaults (not enforcement):

```sh
git config --global user.name "Mojtaba Arvin"
git config --global user.email "m.arvin@live.com"
```

`scripts/check_commit_identity.py` checks all paginated PR commits, distinguishes author from committer, rejects known bot/agent authors and committers, rejects bot co-author trailers, permits only the narrowly matched automation case above, and enforces the maintainer identity when the marker is present. The `Commit identity` workflow uses a standard `pull_request` event with read-only contents, issues, and pull-request permissions, a concurrency guard, no repository secrets, and no write access. It fetches PR refs/body from the Pull Requests API and reads the per-PR approval labels separately through the Issues API, then checks out the exact PR head and validates commit metadata. The research acceptance workflow also runs the test suite. Current enforcement boundary (observed 2026-11-28): the active `Protect research/reboot-core` ruleset requires GitHub Actions checks `gate` and `acceptance`, requires resolved review threads, and requires zero approvals. It does not require the `Commit identity` check. The connected GitHub integration permits ruleset reads but not administration writes, so this change does not modify the ruleset. Consequently, `Commit identity` runs on PRs and reports failures but is not currently a hard merge gate; do not claim otherwise. Making it required needs an authorized repository-administration change.

Git metadata is self-asserted: validation cannot prove who physically typed code or detect every disguised agent identity. The policy therefore combines verified account email, GitHub's author association, explicit AI disclosure, metadata validation, and repository branch/review protections. The validator cannot independently read private verified-email settings or authenticate who applied a label.

Never amend, rebase, or cherry-pick a contributor's work under the maintainer identity. Preserve the contributor's original author fields and add a separate maintainer-authored commit for AI-assisted changes.
