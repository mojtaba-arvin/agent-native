# Research note: Issue title convention

**Classification:** repository process convention  
**Scope:** GitHub Issue metadata and v1 research workflow

## Problem

The repository needs predictable, searchable Issue titles without turning titles into execution ledgers. The v1 plan historically used a bracketed \`[Txx]\` prefix, while the repository-wide contract requires Conventional Commit-style titles. Keeping both as active rules would make task creation ambiguous and encourage priority, phase, or run metadata to leak into titles.

## Decision

Use \`<type>(<scope>): <short, clear description>\` for newly created or intentionally renamed Issues. The accepted lowercase types, scope grammar, examples, and migration policy are maintained in \`docs/issue-title-convention.md\`, the public repository-owned source of usable guidance. \`AGENTS.md\` points contributors to that guide.

Task identity and scheduling remain separate metadata: v1 task IDs are written as \`Task: Txx\` in the Issue body; priority, milestone, labels, dependencies, attempt budgets, and run metadata remain in their corresponding GitHub fields or Issue body. The task branch naming convention \`task/Txx-short-name\` and PR base \`research/reboot-core\` are unchanged.

Existing GitHub Issues are not bulk-renamed. The current repository demonstrates both canonical titles (for example, #290) and historical task-prefixed titles (for example, #287). The latter are legacy records, not an alternative title format. Any later title correction must preserve the complete Issue body, labels, milestone, assignees, dependencies, comments, and relationships.

## Compatibility and boundaries

- No framework architecture, runtime, experiment protocol, or product decision changes.
- The guide does not claim that GitHub itself enforces title syntax at issue creation time.
- The focused Python validator checks the documented grammar, allowed types, good/bad examples, metadata placement, and v1 task/branch references.
- The test lives at \`research/issue_title_tests/test_issue_title_convention.py\`; it is not under the generic \`tests/\` directory.
- The public guidance is self-contained and does not depend on a separate control-plane repository.
- This note records the governance rationale; the canonical instructions remain in \`docs/issue-title-convention.md\`.

## Verification

Run the focused suite with:

\`\`\`sh
python -m unittest discover -s research/issue_title_tests -v
\`\`\`

GitHub Actions must validate the exact pull-request head before merge. A passing documentation test is not a claim that every historical GitHub Issue has already been renamed.
