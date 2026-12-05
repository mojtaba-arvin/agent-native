# E-002 Rust Attempt 1 — Gate 7 provenance acceptance

Research issue: #483

## Objective

Produce a single immutable candidate-local acceptance manifest for Rust/Tokio+Hyper. The manifest must bind the Gate 5 workload traces and Gate 6 process-crash/recovery evidence to the same exact integration SHA, workflow runs, database version, toolchain, fixture corpus, schedule, candidate configuration, and binary digest.

## Same-head evidence rule

The Gate 7 workflow runs only on pushes to `research/reboot-core`. It waits for the latest Gate 5 and Gate 6 push workflows whose `head_sha` exactly equals the Gate 7 workflow's `github.sha`. It rejects missing, stale, failed, or mismatched runs. It downloads the two artifacts by their exact run IDs and verifies both manifests and all referenced checksums before emitting the consolidated manifest.

The Gate 5 and Gate 6 workflows explicitly rerun on a Gate 7 integration push. This ensures both candidate-local evidence packages are produced on the same source SHA as the Gate 7 acceptance manifest.

## Gate 5 validation

- Exact source SHA and workflow run ID.
- 5,000 requests with the registered 60/20/10/10 mix and six retained out-of-mix probes.
- All 5,006 raw traces pass with no violations or HTTP status mismatches.
- Raw trace, request schedule, and run-manifest checksums match.
- Durable job, outbox, worker-result, rebuild, projection, and audit counts match the accepted Gate 5 contract.
- Job replay, injected audit failure and retry, item create/replay identity, and same-key conflict (409) probes pass.
- The manifest explicitly records that this is functional conformance only, not a controlled-host benchmark or capacity claim.

## Gate 6 validation

- Exact source SHA, push workflow run ID, PostgreSQL 16.4, and eight source-pinned lifecycle records.
- The worker process is killed after a committed page; generation/attempt fencing advances from 1/1 to 2/2 after restart.
- The same rebuild run resumes and completes 5,250 items with 5,250 projection rows.
- Exactly one rebuild run, delivered outbox event, and worker result remain.
- The original same-key job submission replays to the same job ID without creating a second job or outbox event.

## Prior gates and decision boundary

Gates 1–3 are carried forward from the previously accepted merged checkpoint recorded in #483; Gate 4 references merged PR #515. The Gate 7 verifier does not silently re-run or weaken those gates.

Completing Rust Gate 7 makes Rust Attempt 1 7/7 only. Paired semantic/trace equivalence remains deferred until Go Attempt 2 independently passes. The consolidated manifest explicitly retains `runtime_selection = No Selection`, `capacity_score = null`, and `controlled_benchmark_host = false`. It makes no throughput, latency, production-SLO, or capacity claim.
