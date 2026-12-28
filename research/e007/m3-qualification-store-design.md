# M3 qualification reference-store design

## Purpose

The M3 qualification path needs a real, license-attributed retail reference dataset that is distinct from the synthetic PostgreSQL fixture used for topology and custody smoke tests. The store is designed to load only the deterministic, sanitized output of scripts/m3_qualification_dataset.py; it must never accept the raw UCI workbook or raw customer/invoice identifiers.

## Source and deterministic identity

- Source: UCI Online Retail, DOI 10.24432/C5BW33, license CC BY 4.0.
- The source manifest pins the archive, workbook, transformation, sampling seed, and derived dataset revision.
- The builder computes the derived dataset SHA-256 over canonical JSON before adding the dataset_sha256 field. The store recomputes that exact digest before writing anything.
- Source archive/workbook digests, derived digest, revision, valid source-row count, aggregate count, and eligibility status must agree between the payload and its summary.

## Private PostgreSQL model

The provisioner creates a dedicated m3_qualification schema with:

- dataset_manifest: immutable provenance, digest, eligibility, and row-count record.
- tenants: opaque tenant-NNNN identifiers and their assigned country.
- records: normalized product-level records partitioned by opaque tenant.
- legacy_records: a deliberately reduced legacy-compatible projection without descriptions.
- shared_skus: the reviewed cross-tenant overlap set.

The schema owner is the provisioning role, not m3_evaluator. The evaluator receives schema USAGE and table SELECT only. Public grants, evaluator CREATE, database CREATE, and TEMPORARY are revoked. Verification reconnects as the evaluator and checks the exact manifest, table counts, read-only privileges, opaque tenant identifiers, legacy-row equality, and shared-SKU cross-tenant integrity.

## Privacy and execution boundary

- Raw CustomerID, InvoiceNo, and InvoiceDate values are never stored in the derived payload or database.
- The sanitized dataset is not committed to the repository and must not be uploaded as a public artifact or printed to logs.
- The future integration must transfer it only through a protected runner-to-evaluator read-only mount. The evaluator network remains restricted to its ephemeral PostgreSQL service; no source download or public egress occurs inside the evaluator container.
- A successful schema provision or custody preflight is not a model qualification result, cohort result, capacity benchmark, or execution authorization.

## Current implementation boundary

The validator, schema provisioner, evaluator-role read-back verifier, and focused unit tests are implemented on the issue-linked execution branch. The module deliberately imports the PostgreSQL driver only inside the database-verification function so importing the package and running dependency-free tests does not require the optional database driver.

The following integration work is still required before M3 can be accepted:

1. Connect the sanitized, pinned dataset handoff to the protected evaluator-container broker without exposing it to the agent process, logs, artifacts, or repository.
2. Invoke schema provisioning using the owner connection and read-back verification using the evaluator DSN inside the isolated container.
3. Bind the exact derived dataset digest/revision into every applicable per-tier run lock and preregistration contract; fail closed on any mismatch.
4. Add an end-to-end ephemeral-PostgreSQL test that provisions the qualification schema, reconnects as the evaluator, verifies exact rows and privileges, and proves write attempts fail.
5. Keep all model/cohort execution disabled until the complete preregistration, immutable model/image pins, randomized trial design, budget, and separate execution authorization are satisfied.

No managed database, paid service, owner-provisioned DSN, or manually supplied credential is required for this CI implementation path.
