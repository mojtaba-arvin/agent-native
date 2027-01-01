# M3 PostgreSQL evaluator custody attestation

## Purpose and qualification boundary

This document describes the version-1 attestation used by the PostgreSQL evaluator-container preflight. It is a **non-qualifying custody check**: it verifies the bounded container/database boundary and explicitly records that no qualification dataset or model/cohort trial was loaded or dispatched.

> **Scope clarification:** this is the legacy synthetic `postgres-preflight` / `m3_reference` contract only. It must not be used to claim qualification-dataset read-back. The separate protected `m3_qualification` read-back is documented in [`M3_QUALIFICATION_DATASET_PREFLIGHT.md`](M3_QUALIFICATION_DATASET_PREFLIGHT.md).

A successful preflight is not evidence that the private qualification oracle is provisioned, that a real cohort is authorized, or that M3 is accepted. It must not be used to infer qualification eligibility or runtime selection.

## Exact schema

The workflow validator in `.github/workflows/m3-evaluator.yml` and the container smoke validator in `scripts/m3_evaluator_internal_network_smoke.sh` require the same exact 19-field mapping:

| Field | Required value |
|---|---|
| `schema_version` | `1` |
| `database_connected` | `true` |
| `reference_digest_verified` | `true` |
| `evaluator_role_read_only` | `true` |
| `outbound_egress_blocked` | `true` |
| `qualification_eligible` | `false` |
| `qualification_dataset_loaded` | `false` |
| `qualification_dataset_eligible` | `false` |
| `qualification_dataset_revision` | `null` |
| `qualification_schema_revision` | `null` |
| `qualification_dataset_sha256` | `null` |
| `qualification_store_digest_verified` | `false` |
| `qualification_store_content_sha256` | `null` |
| `qualification_store_read_only` | `false` |
| `qualification_tenant_count` | `null` |
| `qualification_record_count` | `null` |
| `qualification_legacy_record_count` | `null` |
| `qualification_shared_sku_count` | `null` |
| `model_or_cohort_dispatched` | `false` |

The validators compare the complete mapping, not a permissive subset. Missing, extra, or changed fields fail closed. In particular, dataset/store values remain false or null and cannot imply that qualification material is available.

## Drift prevention

The regression test `PostgresCustodyWorkflowContractTests.test_postgres_workflow_and_container_smoke_share_exact_attestation_schema` parses the expected mappings from both validators and asserts exact equality. This keeps the workflow-level read-back contract aligned with the container smoke contract.

The preflight's database read-only, reference-digest, and outbound-egress-denial checks remain mandatory. The workflow uploads the sanitized attestation and downloads it again for read-back; this transport check does not expand the attestation into a qualification result.

## Evidence classification

- **Contract:** exact non-qualifying schema and cross-validator equality are enforced by source and regression test.
- **Not established here:** private oracle provisioning, qualification-store integrity, real-agent cohort execution, decision-grade measurements, or M3 acceptance.
- **Decision status:** no runtime or cohort outcome is selected from this preflight.

The remaining M3 qualification and preregistration work stays tracked in [Issue #564](https://github.com/mojtaba-arvin/agent-native/issues/564).
