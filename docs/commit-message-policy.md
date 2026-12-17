# Commit message policy

## Purpose and source of truth

This is the canonical commit-subject and PR-title contract for Agent Native. The policy is adapted to the repository's existing Conventional Commit usage and research-specific vocabulary; it does not replace the separate author/committer identity rules in `COMMIT_IDENTITY.md`.

## Header

Use:

```text
<type>(<scope>)!: <short summary>
```

The scope is optional:

```text
docs: clarify the evidence boundary
fix(e009): preserve the absolute request deadline
test(m3-007): verify immutable model-lock metadata
```

- Type is lowercase.
- Scope is optional and, when present, uses lowercase ASCII kebab-case. Use a meaningful subsystem or experiment scope; do not encode an agent, date, run, or branch.
- Separate header fields with exactly one colon and one space.
- Summary must be non-empty, concise, specific, and action-oriented. Prefer lowercase imperative wording. Proper nouns and stable project identifiers may retain their canonical spelling; imperative quality is editorial, not regex-verifiable.
- Maximum subject/header length is 100 characters.
- Do not end the subject with a period.
- Avoid progress-only or vague subjects such as `updates`, `work`, `misc`, `fix stuff`, and `WIP`.

## Allowed types

Use the most specific applicable type:

- `feat` — add a capability.
- `fix` — correct behavior or a defect.
- `docs` — documentation, policy, or specification.
- `test` — tests, evaluation fixtures, or verification.
- `refactor` — restructure without intended behavior change.
- `perf` — performance improvement backed by measurement.
- `ci` — workflows and automation.
- `build` — packaging, dependencies, and build/release infrastructure.
- `chore` — maintenance that does not fit a more specific type.
- `style` — formatting or style-only changes without intended behavior change.
- `audit` — evidence-based audit or review artifact.
- `security` — security contract or mitigation work.
- `research` — research artifacts and reproducible analysis.
- `experiment` — experiment setup or execution protocol.
- `pilot` — pilot orchestration or evidence handling.
- `evidence` — evidence provenance and indexing.
- `benchmark` — benchmark harnesses and measurement contracts.
- `trace` — trace capture or interpretation.
- `metrics` — metric definitions or aggregation.
- `harden` — cross-cutting hardening not better described as `fix` or `security`.
- `semantics` — language/runtime semantic contracts.
- `dispatch` — controlled experiment dispatch mechanics.
- `decisions` — decision records.
- `durability` — durability and recovery contracts.
- `evaluation` — evaluator and acceptance infrastructure.
- `governance` — repository governance and policy.
- `integrate` — integration-only changes where no more specific type applies.
- `reset` — an explicitly documented architecture or experiment reset.
- `merge` — a deliberate merge-base synchronization commit; not a substitute for a feature/fix type.
- `revert` — revert a prior change; identify the reverted commit/change in the body.

Do not invent new types casually. Extend this list only when a distinct repository work category requires it.

## Breaking changes

Mark an incompatible public contract change with `!` immediately before the colon and include one non-empty `BREAKING CHANGE:` footer after a blank line:

```text
feat(api)!: remove the legacy response field

BREAKING CHANGE: clients must read the replacement field
```

A `BREAKING CHANGE:` footer without the header marker, or a marker without a non-empty footer, fails validation.

## PR titles and merge strategy

The repository's active integration ruleset permits rebase merges only. Validate every PR title as the reviewed integration subject, and validate every commit subject in the PR as well. A title edit or new commit triggers the validation workflow again.

The dedicated `commit-message` job runs on `pull_request_target`, checks out the current trusted target-branch ref (not an old base SHA recorded when a long-lived PR was opened), and reads PR metadata/commit messages through the read-only GitHub API. It does not execute PR code. API errors, an empty/truncated commit list, a stale event head, or missing commit metadata fail closed.

The required aggregate `gate` depends on `commit-message` and fails if the dependency fails or is skipped. The historical `Protect research/reboot-core` ruleset required `gate` and `acceptance`; the current default-branch ruleset is tracked separately in the live governance inventory. therefore commit-message validation is required-at-merge through the aggregate `gate`, not through a separately required check context.

### Narrow Gateway GH-020 branch-update exception

GitHub's registered GH-020 update-branch operation creates merge subjects in the fixed form `Merge branch '<base-ref>' into <head-ref>`; GitHub leaves the destination ref unquoted, so this subject cannot satisfy the normal Conventional Commit header. The commit-message job exempts such a subject only when the shared `approved_gateway_branch_update` validator from `scripts/check_commit_identity.py` proves the exact Gateway bot author, `web-flow` committer, exact refs and message, two ordered parents, first parent equal to the immediately preceding PR commit, and second parent present in the current base branch's fetched ancestry. The PR must also carry the maintainer-directed marker and explicit `allow-automation-commits` label.

The workflow reads that label through the Issues API and fetches at most 1,000 current-base commits to prove historical second-parent ancestry. Missing metadata, incomplete ancestry, a stale head/base, or any mismatch fails closed. The exception is shared with the commit-identity workflow; it does not exempt PR titles, ordinary commit subjects, generic merge commits, or other bot authors. The workflow retains read-only `contents`, `issues`, and `pull-requests` permissions and never executes PR code.

## Legacy-history transition

The default branch `research/reboot-core` was completely enumerated on 2026-11-30: 1,853 commits from the initial repository commit through `b496a11f366404cf25c6857977a50f1ab9230fea`. A full-message inventory found 1,756 subjects with a recognizable type-like header and 97 free-form subjects without one. Of the header-shaped subjects, 74 used the legacy `e009:` experiment prefix and one used `style:`; `style` is retained as an allowed type, while new E-009 work should use a semantic type with an `e009` scope (for example `fix(e009)`). The inventory also found 34 uppercase/non-kebab scopes and 54 merge commits. No subject exceeded 100 characters or ended in a period; there were no breaking-change markers, `Co-authored-by` trailers, or bot-authored commits in this history snapshot. This is a descriptive classification, not a claim that historical messages violated an earlier policy: no normative commit-message policy existed. Experiment-specific and free-form historical subjects are retained as history and are not rewritten.

At the same snapshot, all 18 pre-existing open PRs were enumerated with complete commit lists (134 PR commit entries in total; each PR had fewer than 100 commits). Their titles were audited separately. Two titles with uppercase scopes / legacy task-style syntax were corrected to lowercase Conventional-style titles (#326 and #350). After opening this enforcement PR, the repository had 19 open PRs and 161 PR commit entries; all 19 current PR titles pass the new deterministic header/type/scope/length/punctuation validator. Of those 161 commit subjects, 157 match the new deterministic grammar and four use the legacy uppercase `T16` scope on PR #326. Those four are pre-cutoff and are preserved rather than rewritten:
- `9275e642c85c83f871f99d877ff5c6d131f0605e` — `test(T16): isolate rate-limit-safe evidence release discovery`
- `6722b5643a3057e84785cd8d785c50c0339a00fe` — `test(T16): cover immutable evidence tag discovery`
- `1cf4d3d61800a6923e2b88fb70af0969f40b778c` — `fix(T16): use immutable tags for acceptance evidence discovery`
- `c059a67ac50307f26e7ddfbc33ed3b53fdc6aad2` — `test(T16): verify deterministic newest matching evidence selection`

The PR #326 title and subsequent maintainer-authored commit use lowercase `t16`; the original four commit objects and their author attribution remain unchanged. This does not claim that every legacy commit subject already matches the new grammar.

No historical commit is rewritten. To make the transition explicit and preserve attribution, commit subjects authored before **2026-12-01 00:00:00 UTC** are inventoried and grandfathered by CI. The validator still enumerates every commit and requires its SHA, message, and author timestamp; missing metadata fails closed. Commits authored on or after the cutoff must satisfy this policy. PR titles are validated immediately, including titles on existing PRs.

This is a one-time migration boundary, not a permanent bypass. After the cutoff, new commit subjects and all PR titles must comply. Historical free-form and experiment-specific messages remain audit findings, not rewritten history.

## GitHub-generated merge commits

The repository uses merge commits to preserve existing commit graphs. A standard GitHub merge subject (`Merge pull request #N from OWNER/BRANCH`) is accepted only when the trusted base-branch workflow independently queries GitHub's commit-associated pull requests and proves all of the following:

- The commit has exactly two parents.
- GitHub reports an associated PR as merged and its `merge_commit_sha` equals the commit SHA.
- The PR number, source owner, and source branch match the merge subject.
- The second parent equals the merged PR's exact head SHA.
- The evidence contains the exact ordered pair of parent SHAs.

The validator receives this evidence from the trusted `pull_request_target` workflow. A merge-looking subject without matching merged-PR evidence is still rejected. Generic bot merge messages, manually fabricated merge subjects, and unverified merge commits receive no exemption. This exception preserves GitHub-created merge topology without weakening the Conventional Commit rule for ordinary commits.

## Local validation

Install the optional native Git hook:

```bash
python3 scripts/install_commit_hook.py
```

Run the validator directly:

```bash
python3 scripts/check_commit_message.py --message-file .git/COMMIT_EDITMSG
python3 -m unittest discover -s tests -p 'test_commit_message*.py' -v
```

The local hook is convenience feedback only. It can be bypassed or may not be installed; it does not prevent branch/ref creation. Required-at-merge enforcement is provided by the protected branch's aggregate `gate`.

## Scope of enforcement

- Deterministic: header grammar, allowed type, scope syntax, exact separator, non-empty summary, 100-character subject limit, trailing period, and breaking-marker/footer structure.
- Editorial: whether the summary is truly imperative, sufficiently meaningful, or the most specific type. Reviewers remain responsible for these judgments.
- Author/committer identity and bot exceptions remain governed separately by `COMMIT_IDENTITY.md` and the `Commit identity` workflow.
- PR CI validates only after a PR exists; it is not a ref-creation hook.
