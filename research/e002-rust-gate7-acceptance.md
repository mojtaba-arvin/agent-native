# E-002 Rust Attempt 1 — Gate 7 provenance acceptance

Research issue: #483

## Objective

Produce a single immutable candidate-local acceptance manifest for Rust/Tokio+Hyper. The manifest must bind the Gate 5 workload traces and Gate 6 process-crash/recovery evidence to the same exact integration SHA, workflow runs, database version, toolchain, fixture corpus, schedule, candidate configuration, and binary digest.

## Same-head evidence rule

The Gate 7 workflow runs only on pushes to `main`; `research/reboot-core` is a historical ref. It waits for the latest Gate 5 and Gate 6 push workflows whose `head_sha` exactly equals the Gate 7 workflow's `github.sha`. It rejects missing, stale, failed, or mismatched runs. It downloads the two artifacts by their exact run IDs and verifies both manifests and all referenced checksums before emitting the consolidated manifest.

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

## Verified candidate-local acceptance — 2026-12-06

Rust Attempt 1 is accepted 7/7 on integration source SHA
`d84302138b1ac4fce2d971d2ea8a673d2432605e`.

- Gate 5 push run [47681724412](https://github.com/mojtaba-arvin/agent-native/actions/runs/47681724412), artifact [16001546434](https://github.com/mojtaba-arvin/agent-native/actions/runs/47681724412). 5,000 scheduled requests, 5,006 raw trace records, zero failures. Run-manifest SHA-256: `6bdd0c04ac7539779c22895ae38539093478a079dcf5f81150a62aa5fee7901d`; raw-trace SHA-256: `c9e643f2c5eca5441df0bd174135aa214820495bb404e5f5f231d9a9ad9e77cb`; canonical request-schedule SHA-256: `551b59a75a618826e09d9cabc6aaf6ca24b1c7cdce7fb8b6cc9b1b709a3ae2cc`.
- Gate 6 push run [47681724302](https://github.com/mojtaba-arvin/agent-native/actions/runs/47681724302), artifact [16000174550](https://github.com/mojtaba-arvin/agent-native/actions/runs/47681724302). Eight lifecycle records; JSONL SHA-256: `86194f6535782946176d1bb055755b29366dc996b2ad971ec8a754f698799d73`.
- Gate 7 push run [47681724401](https://github.com/mojtaba-arvin/agent-native/actions/runs/47681724401), artifact [16001815501](https://github.com/mojtaba-arvin/agent-native/actions/runs/47681724401). All seven gate statuses are accepted; consolidated manifest SHA-256: `b8a416e7befa46bd09e3e5c70132da770b34eacc80b15a8b0f34e2e44fc6efc0`.

The exact source SHA and every listed manifest/trace/lifecycle digest were independently checked against the downloaded artifacts. This remains candidate-local functional/recovery acceptance only; paired equivalence, capacity qualification, and runtime selection are not accepted by this record.
