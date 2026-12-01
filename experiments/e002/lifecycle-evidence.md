# E-002 PostgreSQL lifecycle evidence

The Layer 1 CI job emits a source-pinned evidence bundle for PostgreSQL-backed product tests. The bundle is uploaded as `e002-lifecycle-evidence-<run-id>-<attempt>`, including on failed runs.

## JSONL record

Each line uses `e002.lifecycle.v1` and contains:

- `source_sha`: exact PR head SHA (or pushed commit SHA), never the synthetic PR merge SHA
- `run_id`, `workflow`, `trace_id`, and `test_name`
- `schema` and the observed PostgreSQL server version
- `stage` and `observed_at_ms`
- `details`: selected, structured observations such as fixture IDs, request outcomes, persisted job/item state, outbox event IDs, idempotency outcomes, audit counts, lease owner/fencing values, rollback counts, and retry results

Rust and Python tests write separate per-test JSONL files. The cancellation-consumer and worker-stop-ack traces are separate from the HTTP workload trace.

## Manifest

`manifest.json` pins the same source SHA and workflow run, records the test command, PostgreSQL versions and schemas, enumerates test identities and fixture IDs, and contains SHA-256 digests and record counts for every JSONL artifact. CI validates the required test identities before upload.

## Trust and interpretation

- Test IDs and tenant names are deterministic synthetic fixtures, not customer data.
- DSNs, passwords, bearer credentials, HMAC keys, and authorization headers are never emitted. The Python writer redacts sensitive-key fields; Rust writers only serialize explicitly selected fixture and lifecycle fields.
- A rollback trace records the observed zero/unchanged durable state after the injected failure. A retry trace records the actual persisted result after restart.
- These artifacts are operational lifecycle evidence only. They are not benchmark scores, runtime-selection evidence, or proof of exactly-once external side effects.
- A missing required test trace or source-SHA/run mismatch fails manifest validation; the upload step still runs with `if: always()` so partial failure evidence is retained.

## Local generation

With PostgreSQL configured through `AGENT_NATIVE_E002_POSTGRES_DSN`:

```bash
export E002_LIFECYCLE_EVIDENCE_DIR=/tmp/e002-lifecycle-evidence
export E002_SOURCE_SHA="$(git rev-parse HEAD)"
cargo test --locked --manifest-path experiments/e002/rust/Cargo.toml
python -m unittest discover -s experiments/e002 -p 'test_postgres_reference_adapter.py' -v
python -m unittest discover -s experiments/e002 -p 'test_cross_engine_trace_parity.py' -v
PYTHONPATH="src:experiments/e002" python -m unittest tests.test_production_core_postgres -v
python experiments/e002/lifecycle_evidence.py manifest \
  --directory "$E002_LIFECYCLE_EVIDENCE_DIR" \
  --source-sha "$E002_SOURCE_SHA" \
  --run-id local --workflow local --event-name local \
  --test-command "cargo test; E-002 PostgreSQL unittest suites"
```
