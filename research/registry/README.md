# Immutable research registry

This directory contains evidence-integrity artifacts, not project-management state.

- `preregistrations.json`: frozen and historical experiment manifest registry.
- `decision-events.jsonl`: append-only, hash-chained pins for decision, preregistration, and run-ledger evidence.
- `run-ledger.jsonl`: append-only execution/evidence events.

Do not rewrite historical records. New preregistrations and run evidence must follow the registered append-only/hash-chain procedure and be reviewed through the appropriate GitHub Issue and PR. GitHub Issues/PRs/Projects/Milestones are the only live task and roadmap state.
