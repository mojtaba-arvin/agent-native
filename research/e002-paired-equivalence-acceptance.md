# E-002 paired candidate Gate 7 evidence review

Research issue: #483

## Accepted candidate source SHAs

Rust accepted source SHA: `d84302138b1ac4fce2d971d2ea8a673d2432605e`

Go accepted source SHA: `1a9a41af5e55ba960329ed9cd5635024bf1f23b7`

These are candidate-local accepted source SHAs, not a claim that the two historical Gate 7 runs were produced on one commit. The paired workflow's preflight verifies that each candidate tree and the shared workload/contract inputs are unchanged from its reviewed accepted SHA to the current integration SHA. The paired workload itself will then build and execute both candidates from one exact current integration SHA.

## Rust Gate 5/6/7 — source `d84302138b1ac4fce2d971d2ea8a673d2432605e`

- Gate 5 run #47681724412; artifact #16001546434; `run_manifest.json` SHA-256: `6bdd0c04ac7539779c22895ae38539093478a079dcf5f81150a62aa5fee7901d`.
- Gate 5 manifest: `status=pass`, 5,000 requests, 0 failures, 5,006 raw trace records. Measurement class is `functional_conformance_only`; `capacity_score=null`.
- Gate 6 run #47681724302; artifact #16000174550; `manifest.json` SHA-256: `0b3ef564460e9c15430be9c028813ed8b8ea2e3d0b71353f3700f9c8a36fcb24`.
- Gate 6: 8 lifecycle records on PostgreSQL 16.4; recovery advances attempt/generation from 1/1 to 2/2; one rebuild run, one delivered event, one worker result; idempotency replay returns the same job without a duplicate outbox event.
- Gate 7 run #47681724401; artifact #16001815501; `rust-attempt-1-acceptance.json` SHA-256: `b8a416e7befa46bd09e3e5c70132da770b34eacc80b15a8b0f34e2e44fc6efc0`.
- Gate 7 acceptance status is `pass`; gates 1–7 are recorded accepted for the Rust candidate. Gate 5 and Gate 6 manifest checksums were independently recomputed and match the Gate 7 acceptance record.

## Go Gate 5/6/7 — source `1a9a41af5e55ba960329ed9cd5635024bf1f23b7`

- Gate 5 run #47678970722; artifact #15999968786; manifest SHA-256: `26b14a6dba24b7de85af3d122505464e76893cb946f897231a254ceced2046c0`.
- Gate 6 run #47678970857; artifact #15999239395; manifest SHA-256: `3ba0b82bf51cc8d2dcdfeca01cd6d35442a3a372505047c78537764a29fcb313`.
- Gate 7 run #47678970754; artifact #16000440832; `gate7_manifest.json` SHA-256: `bde1c828952510c273c85cf03c94fe8a43c89f0710067b1789acdfa8790252c2`.
- Go Gate 7 manifest reports `status=pass`, `attempt=2`, and gates 1–7 accepted. Its Gate 5/6 manifests are accepted and their hashes are embedded in the Gate 7 manifest. The Gate 7 manifest checksum was independently recomputed and matches its `.sha256` file.

## Paired semantic and trace equivalence — accepted 2026-12-07

The push-only paired workflow passed on exact integration source SHA
`1c6d3734eebed800ce95b023a512923ba6281e2e`:

- Workflow run #47875636969; artifact #16085027352.
- Paired report SHA-256: `1f99f9a2bfb277cff997d3a3a53f574e445f0771f1e6fdc729b4f55f1fcd5601`.
- Result: `status=equivalent`, `semantic_equivalence=true`,
  `blocking_mismatch_count=0`, `matched_sequence_count=5006`.
- Both candidate manifests report `status=pass`, 5,000 requests, 5,006 raw
  trace records, and zero failures.
- Both candidates used seed `e002-rust-go-paired-20261206-v1`, schedule SHA-256
  `b4ed6bced66c7a0b2c4e290b54ff812bd146c3246618b58959912992397de0d4`,
  fixture SHA-256
  `eb3bb8319e54401e7359463f8e0fe1d5c6b6ee96547c7a6a24da97ef5bffc19b`, and
  workload-spec SHA-256
  `d37e5459d4d0a2e85009bb7c20b8a5dcaad944edea89b940056d2118f7dac435`.
- Rust manifest SHA-256:
  `ad2db09f8665a5fe8ba987f1336dc889585bad7b9fd8db95d7b2a7cf17c89bea`;
  Rust raw trace SHA-256:
  `fe7b8d514f651698dde839a04ccf9e2ece81d3eb31258901f1f25cad243a9e71`.
- Go manifest SHA-256:
  `7725b565876bae0b76466bbf8d235f27107770937c155493466a25db100b91c2`;
  Go raw trace SHA-256:
  `d73760fc53b385c6a51c215e6ce7e77561592c5e07bcc589ee674df9747a856a`.
- Both manifest sidecars were independently recomputed against the exact
  `run_manifest.json` bytes; both raw-trace digests matched their manifests.
- The only differences were 4,755 diagnostic-only
  `audit.authz_reason_code` values. No blocking semantic mismatch was found.
- The earlier run #47635545919 is retained as historical invalid evidence: it
  correctly rejected the producer/validator manifest-checksum convention before
  the exact-byte correction was merged and re-run.

The current `research/reboot-core` head
`d78db84d455b344a568549778ba55f0454aec9ed` is four commits ahead of the paired
source. Its only changed paths are the T02 analyzer README, analyzer, and
analyzer tests; neither candidate implementation, paired comparator, workload,
nor paired workflow changed after the accepted paired run.

## Decision boundary

Both candidate-local Gate 7 acceptance packages and the paired semantic/trace
equivalence package are now reviewed and checksum-verified. This completes the
#483 seven-gate Rust/Go workload acceptance. It does not complete #484's
controlled-host decision cohort.

The accepted Gate 5 and paired evidence are functional conformance only. No
controlled-host benchmark, capacity score, throughput/latency claim,
production-SLO claim, or runtime choice is authorized. Keep
`capacity_score=null`, `performance_claim=false`, and
`runtime_selection=No Selection` until #484 completes its independent
controlled-host and preregistration requirements.

## Report checksum integrity and reproducible reruns — #716

The paired comparator CLI serializes `paired-equivalence.json` as UTF-8, indented JSON with a final newline, hashes those exact bytes, and writes the digest to `paired-equivalence.json.sha256`. The CLI regression test `test_paired_report_sidecar_hash_matches_exact_report_bytes` verifies the sidecar against the complete file bytes, including that final newline.

The paired workflow now supports a manual `workflow_dispatch` rerun with an optional `gateway_request_id` input and a correlated run name. The job is restricted to the canonical `main` branch; `research/reboot-core` is historical only. A push changing this workflow also triggers the existing push path filter. Before running either candidate, the workflow rechecks that both candidate code trees still match their accepted Gate 7 source pins; a mismatch defers the workload rather than silently updating the pins.

For every uploaded paired artifact, independently verify all four digest relationships:
- Report: SHA-256 of the exact `paired-equivalence.json` bytes equals the first token in `paired-equivalence.json.sha256`.
- Each candidate manifest: SHA-256 of the exact `run_manifest.json` bytes (including its final newline) equals the first token in `run_manifest.sha256`.
- Schedule: SHA-256 of `request_schedule.json` after removing its terminal newline equals `schedule_sha256` in that candidate's manifest (the comparator's canonical schedule convention).
- Trace: SHA-256 of the exact `raw_trace.jsonl` bytes equals `raw_trace_sha256` in that candidate's manifest.

This integrity check is independent of the semantic comparison result. A workflow or artifact-upload success is not a semantic-equivalence, capacity, or runtime-selection claim. Preserve mismatches and invalid metadata; do not update accepted candidate pins without the separate candidate-local Gate 5/6/7 evidence.
