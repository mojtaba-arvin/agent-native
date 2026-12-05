# E-002 Rust Gate 6 — process crash and recovery

Research issue: #483

## Objective

Prove that the Rust v0.1 durable job supervisor recovers correctly after its operating-system process is killed while a PostgreSQL-backed rebuild is in progress. This is a candidate-local recovery gate, not a performance benchmark.

## Test protocol

1. Admit one allowlisted `items.rebuild` job through the v0.1 HTTP lifecycle into an isolated PostgreSQL schema.
2. Start a separate Rust test-binary process running the real supervisor against that schema.
3. A test-only hook pauses the worker only after a rebuild page and its lease renewal have committed. The hook is compiled only under `cfg(test)`; it does not exist in the production binary.
4. The parent test verifies the job is non-terminal at generation 1 / attempt 1, then kills the child process and confirms it did not exit cleanly.
5. After the process is gone, expire the abandoned outbox lease and start a fresh supervisor with a different worker identity.
6. Verify lease reclaim advances execution generation and attempt count, and the same rebuild run resumes from its durable cursor.
7. Verify exactly one rebuild run, one delivered outbox event, one worker result, all 5,250 projection rows, and a completed terminal job.
8. Replay the original same-key `jobs.submit` request after restart and verify the original job ID is returned without creating another job or outbox event. The evidence manifest pins the exact source SHA and workflow run.

## Evidence and acceptance

The dedicated Gate 6 workflow records source-pinned JSONL lifecycle stages and validates the manifest before uploading the artifact. The exact-head artifact must show the process kill, pre-crash durable page, post-restart reclaim, completed job, and integrity counts. Any timeout, stale generation, duplicate run, missing projection row, duplicate job/outbox admission on replay, or missing trace fails the gate.

This workflow does not claim Gate 7 final acceptance, start Go Attempt 2, run the controlled T02 benchmark cohort, compute a score, or select a runtime. Gate 6 acceptance remains separate from the already accepted Rust Gate 5 workload evidence.
