# M3 qualification dataset review

**Review date:** 2026-12-29  
**Decision:** QUALIFIED WITH EXPLICIT LIMITATIONS FOR THE DEFINED M3 TASK CORPUS  
**Dataset revision:** `m3-uci-online-retail-qualification-v1`

## Scope of this decision

This review covers only the reference data needed by the three defined M3 software-engineering tasks:

1. item lookup / operation addition;
2. backward-compatible descriptive-field addition;
3. isolation between synthetic benchmark tenant partitions.

It does not qualify the source as a representative retail population, a real multi-organization tenancy dataset, a demand-forecasting dataset, or a general model-training corpus. The qualification is task-contract-specific.

## Provenance and licence

- **Source:** UCI Machine Learning Repository, *Online Retail*, dataset 352.
- **DOI:** [10.24432/C5BW33](https://doi.org/10.24432/C5BW33).
- **Dataset page:** https://archive.ics.uci.edu/dataset/352/online+retail
- **Download:** https://archive.ics.uci.edu/static/public/352/online+retail.zip
- **Licence declared by UCI:** [Creative Commons Attribution 4.0 International](https://creativecommons.org/licenses/by/4.0/).
- **Required attribution:** Chen, D. (2015). *Online Retail* [Dataset]. UCI Machine Learning Repository. https://doi.org/10.24432/C5BW33.

The private PostgreSQL schema contract is pinned as `m3-qualification-postgres-v1`. The source manifest pins the archive SHA-256 as `f5385cbb54bbebf7196389109c6b0621faab0c304e3702548165e71c84aede8b`, the workbook SHA-256 as `43465a06f2ccf7c8b5bd2892bc7defb52f97487934fe93b16ae4c3936424676d`, and the derived dataset SHA-256 as `f57dc846afa065f696a3e083356cec9da45982a04382a71204fb98d9799fb6c7`. The transformation version and deterministic sampling seed are recorded in `experiments/e007/reference-fixtures/m3-qualification-source.json`.

This is a technical provenance/licence review of the metadata published by UCI, not a legal opinion. The source attribution and licence notice must remain with any derived copy.

## Source scope and representativeness

UCI describes the source as transactions from one UK-based non-store online retailer over 2010–2011; the retailer mainly sold unique all-occasion gifts and many customers were wholesalers. It is therefore a narrow, historical, single-retailer source.

That limitation is material:

- it does not contain independent retailer or SaaS-organization tenants;
- it does not represent modern retail systems or broad geographic/sector coverage;
- invoice identifiers and timestamps are excluded from the derived reference;
- it cannot support demand forecasting, seasonality, inventory replenishment, or supply-chain claims.

The derived tenant labels are **synthetic benchmark partitions** created from source `CustomerID` groupings. They are opaque labels, not actual organizational tenants. The tenant-isolation task can therefore test cross-partition authorization and data-access invariants, but results must not be described as validation against real multi-tenant customer organizations.

## Derived task coverage

The pinned transformation produces eight opaque benchmark partitions with twenty product-level records per partition (160 records total), a legacy-compatible subset (56 records in the pinned source-probe result), and at least three SKUs shared across partitions.

| M3 task | Supported evidence | Limitation |
|---|---|---|
| Item lookup / operation addition | SKU, normalized product name, description, price, quantity, and country attributes | Product-level aggregates only; not invoice-level behavior |
| Backward-compatible descriptive field | Current records include descriptions; the legacy subset omits that field | Tests schema compatibility, not historical application migrations |
| Tenant isolation | Opaque partition IDs and deliberately shared SKUs create cross-partition access cases | Synthetic partitions only; not real organization tenancy |

The transformation excludes `InvoiceNo`, `InvoiceDate`, and raw `CustomerID`. Raw customer identifiers are used transiently for deterministic grouping and are not emitted. Country is retained only as a public market attribute; it is not used as a claim about real tenant identity.

## Privacy and custody controls

The intended runtime boundary is:

1. the host broker downloads the public archive, checks the pinned archive digest, and mounts the archive and source manifest read-only;
2. the protected evaluator container parses the archive and builds the derived dataset;
3. the derived records are loaded into the ephemeral PostgreSQL `m3_qualification` schema;
4. the `m3_evaluator` database role receives SELECT-only access; CREATE, TEMPORARY, INSERT, UPDATE, DELETE, and TRUNCATE are denied;
5. the agent workspace and agent container receive neither the source mount nor a database route;
6. public evidence contains only revision/digest/count/privilege attestations, never source rows, raw identifiers, or the private reference fixture.

The store read-back check recomputes a canonical digest from the database-owned tenant, record, legacy-record, and shared-SKU tables and compares it with the expected content digest, in addition to checking the manifest, row counts, and read-only privileges.

## Qualification decision

**Qualified with explicit limitations for the three M3 task contracts above.** The source is adequate as a pinned, reproducible retail reference for item lookup and compatibility cases, and as the basis for synthetic cross-partition isolation tests. It is not evidence of real-world tenant isolation or broad retail generalization.

The container integration and its Gateway-dispatched hidden-oracle preflight must pass before this review is treated as operationally validated. No model, cohort, or controlled-host workload is authorized by this decision.

## Remaining M3 gates

This review does not complete or authorize:

- exact model identities and immutable model revisions for each tier;
- exact agent-runner and evaluator image digests;
- complete per-tier run locks and randomized preregistration;
- the no-cost acceptance contract and its enforceable budget ceiling;
- a successful end-to-end evaluator preflight and evidence read-back.

The cohort remains `preregistered=false`, `execution_allowed=false`, and `no_apply=true` until those independent gates are completed.
