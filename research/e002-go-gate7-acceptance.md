# Go Attempt 2 — E-002 Gate 7 same-source evidence

## Purpose

Gate 7 is a candidate-local provenance gate. It joins the Go Attempt 2 Gate 5 functional-conformance run and Gate 6 durable-recovery run only when both artifacts belong to the exact same integration source SHA and successful push-triggered workflow attempts.

Gate 7 does not measure throughput, latency SLOs, production capacity, or select a runtime. The manifest must keep `controlled_benchmark_host=false`, `capacity_score=null`, `performance_claim=false`, and `runtime_selection=No Selection`. Paired Rust/Go semantic and trace equivalence remains a separate acceptance step.

## Accepted implementation lineage

- Go Gate 4 product HTTP contract: [PR #562](https://github.com/mojtaba-arvin/agent-native/pull/562), merge commit `8f87a95aa92816466f7c6442e43170b2efbdc25d`.
- Go Option A audit/idempotency follow-up and Gate 5 conformance: [PR #693](https://github.com/mojtaba-arvin/agent-native/pull/693), merge commit `b53ccdfcb8fb3c6b14a66a24b0c54725df26fb80`.
- Go Gate 5 workflow: `.github/workflows/e002-go-gate5.yml`.
- Go Gate 6 workflow: `.github/workflows/e002-go-gate6.yml`.

## Gate 5 artifact contract

The verifier requires the source-pinned `run_manifest.json`, `run_manifest.sha256`, `raw_trace.jsonl`, and `request_schedule.json`. It validates the manifest/trace/schedule digests, exact GitHub run ID and attempt, Go 1.23.12, PostgreSQL 16.4, the registered 5,000-request 60/20/10/10 mix, 5,006 raw records, six out-of-mix probes, durable database counts, and the audit-before-response failure/replay/idempotency probes.

The Gate 5 evidence remains functional conformance only. The GitHub-hosted runner is not the controlled benchmark host, and no capacity score is emitted.

## Gate 6 artifact contract

The verifier requires the exact push run and source SHA, one JSONL artifact with 19 records, two test identities, four fixture IDs, two isolated PostgreSQL schemas, and PostgreSQL 16.4. It validates both the 11-record durable lifecycle/cancellation/shutdown sequence and the eight-record OS process-crash/recovery sequence.

The crash sequence must show a committed 100-item page before process termination, lease expiry, generation/attempt 1/1 to 2/2 reclaim, completion of 5,250 items and projection rows, one durable job/outbox/delivery/rebuild/worker result, and idempotent replay without a duplicate outbox event.

## Exact-run selection and artifact retention

The push-only Gate 7 workflow waits for the latest completed successful Gate 5 and Gate 6 runs with:
- `head_sha == GITHUB_SHA`;
- `head_branch == research/reboot-core`;
- `event == push`;
- the exact workflow name and artifact name;
- a current-attempt artifact created no earlier than that run attempt's start.

The workflow downloads by exact artifact ID rather than by a reusable name alone, verifies all internal hashes and record contracts, then emits `gate7_manifest.json` plus a SHA-256 sidecar. The Gate 7 artifact is retained for 90 days.

## Decision boundary and next work

A successful Gate 7 proves only that Go Attempt 2 has a source-bound, internally consistent Gate 5/6 evidence bundle. It does not complete paired Rust/Go semantic/trace equivalence, authorize a controlled T02 cohort, provide a capacity score, or select Rust versus Go. Those remain governed by parent issue #483 and the separately registered T02 host/cohort prerequisites.

## Verified candidate-local acceptance — 2026-12-06

Go Attempt 2 is accepted 7/7 on source SHA
`1a9a41af5e55ba960329ed9cd5635024bf1f23b7`.

- Gate 5 push run [47678970722](https://github.com/mojtaba-arvin/agent-native/actions/runs/47678970722), artifact [15999968786](https://github.com/mojtaba-arvin/agent-native/actions/runs/47678970722). 5,000 scheduled requests, 5,006 raw trace records, zero failures. Run-manifest SHA-256: `26b14a6dba24b7de85af3d122505464e76893cb946f897231a254ceced2046c0`; raw-trace SHA-256: `68fccb352215e123b66c35a3b87fe4a354d9f2e01d8ea63e290b497145719f30`; canonical request-schedule SHA-256: `b8293275abcf66a9820034a0cdaac0d3b43d0d87ef92ceafd088e131bee65727`.
- Gate 6 push run [47678970857](https://github.com/mojtaba-arvin/agent-native/actions/runs/47678970857), artifact [15999239395](https://github.com/mojtaba-arvin/agent-native/actions/runs/47678970857). Nineteen lifecycle records; JSONL SHA-256: `8e7508b11c113251ea3fa860455a1cffa886b8911a06a6a4fd99fdbd23978d84`.
- Gate 7 push run [47678970754](https://github.com/mojtaba-arvin/agent-native/actions/runs/47678970754), artifact [16000440832](https://github.com/mojtaba-arvin/agent-native/actions/runs/47678970754). All seven gate statuses are accepted; consolidated manifest SHA-256: `bde1c828952510c273c85cf03c94fe8a43c89f0710067b1789acdfa8790252c2`.

The exact source SHA and every listed manifest/trace/lifecycle digest were independently checked against the downloaded artifacts. This remains candidate-local functional/recovery acceptance only; paired equivalence, capacity qualification, and runtime selection are not accepted by this record.
