# M3 protected qualification-dataset preflight

**Status:** operational preflight passed; cohort remains unqualified.

The Gateway-dispatched `hidden-oracle-preflight` completed successfully on 2027-01-01. It loaded the qualification-eligible UCI Online Retail dataset into the protected ephemeral PostgreSQL `m3_qualification` schema, read the store back through the evaluator-only role, and verified the content digest. No model or cohort was dispatched.

| Evidence | Value |
|---|---|
| Target issue | #564 |
| Gateway request | #20356 |
| Gateway request ID | `agent-native-e007-hidden-preflight-20270101-564-2` |
| Workflow run | [#53162315677](https://github.com/mojtaba-arvin/agent-native/actions/runs/53162315677), attempt 1 |
| Source commit | `ba646d9a7a8b5662da8cabb921f2b488f2e9931c` |
| Artifact | #18411181612 |
| Artifact ZIP SHA-256 | `c652685ccdf06a691998683bf3006544e6d39dfb960fb8320364d74de5447070` |
| Evaluator image | `ghcr.io/mojtaba-arvin/agent-native-m3-evaluator-hidden-preflight-v2@sha256:36531d536facafc509c79bb46b7000a317095b9523326aaf1fc74b88e3f3ee3c` |
| PostgreSQL service | `amd64/postgres:16.16@sha256:73e58c1416f6a41db12def341b6ae0b2da6f279e7a8474c866ea7f81c5634986` |

## Qualification dataset read-back

| Field | Verified value |
|---|---|
| Dataset revision | `m3-uci-online-retail-qualification-v1` |
| Dataset SHA-256 | `f57dc846afa065f696a3e083356cec9da45982a04382a71204fb98d9799fb6c7` |
| PostgreSQL schema revision | `m3-qualification-postgres-v1` |
| Protected-store content SHA-256 | `7e0acae79538588d0eed61a8a434c7ef93ff9fcf24030c3c38559ea4ada08d08` |
| Tenants | 8 synthetic CustomerID partitions |
| Records | 160 |
| Legacy records | 56 |
| Shared SKUs | 3 |
| Dataset eligible | `true` |
| Dataset loaded | `true` |
| Store digest verified | `true` |
| Evaluator role read-only | `true` |
| Outbound egress blocked | `true` |

The tenant labels are synthetic benchmark partitions derived from UCI CustomerID groupings; they are not real organizations. The dataset supports only the three task contracts documented in [M3_QUALIFICATION_DATASET_REVIEW.md](M3_QUALIFICATION_DATASET_REVIEW.md).

## Isolation and authorization boundary

The sanitized artifact confirms:

- PostgreSQL connection succeeded inside the protected evaluator container.
- The evaluator role was read-only and the protected-store digest matched the pinned dataset.
- Outbound egress was blocked.
- The private per-run fixture, private seed, and raw trace were not exported.
- `execution_allowed=false`, `no_apply=true`, and `model_or_cohort_dispatched=false`.

The artifact's `qualification_eligible=false` is the status of this preflight as a cohort result; it does **not** contradict `qualification_dataset_eligible=true`. This run proves dataset custody/read-back only. It is not a model result, a completed M3 cohort, capacity evidence, or execution authorization.

## Remaining M3 gates

Issue #564 remains open. The following are still unfrozen:

- Exact strong/medium/weak model identities and immutable revisions.
- Agent and real evaluator/scoring image pins and runner/hardware contract.
- Per-tier immutable run locks, sampling parameters, repetitions, randomized order, and failure/exclusion rules.
- Zero-cost accounting contract and per-run/cohort ceilings.
- Independent preregistration and the separate explicit cohort-execution authorization.

Do not change `preregistered=false`, `execution_allowed=false`, or `no_apply=true` until those gates are independently satisfied.
