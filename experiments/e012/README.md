# E-012 — Existing backend frameworks as external baselines

**Status:** source-backed comparison and experimental protocol established; framework execution and real-agent cohorts are not yet run; results are not yet recorded. No winner.

## Purpose and boundary

E-012 measures what established backend frameworks provide and where agent-authored backend work incurs setup, integration, debugging, and repair cost. Every framework in this experiment is an **external benchmark arm**. Agent Native's own service model, compiler/runtime, persistence contract, authorization semantics, and agent interface remain independently owned. No candidate framework is an implementation dependency.

This experiment complements:
- [E-007](../e007/README.md), which defines public backend-agent task statements and trace metrics but does not yet provide a fully isolated hidden-oracle execution environment or accepted real-agent cohort;
- [E-001](../e001/README.md), which compares service representations without existing backend frameworks;
- [E-002](../e002/README.md), which compares execution substrates, not full-stack framework ecosystems.

## Candidate coverage

The source-backed matrix covers Django, FastAPI, Go `net/http` and chi, Rails, Laravel, NestJS, Spring Boot, and ASP.NET Core. The first experimental tranche should use **Django, FastAPI, Rails, NestJS, and ASP.NET Core**; this spans Python, Ruby, TypeScript, and .NET while keeping the candidate set bounded. Go `net/http` and chi are secondary baselines. Spring Boot and Laravel remain in the source matrix until their pinned runnable arms are ready.

The first tranche is not a statistical agent comparison. It is an executable reference-application and black-box conformance comparison. Agent productivity claims require a separately authorized, isolated E-007-style cohort with hidden acceptance oracles and complete raw traces.

## Artifacts

- [Feature matrix](feature-matrix.md): documented capability availability, integration boundary, and source references.
- [Experimental protocol](protocol.md): matched tasks, controls, measurements, failure classes, and preregistration requirements.
- [Public HTTP contract](contract.md) and [conformance probe](conformance.py): a sequential black-box contract check, not an agent or performance benchmark.
- [Candidate registry](candidates.json): machine-readable candidate IDs, ecosystems, and benchmark-only status.
- [Source registry](sources.json): official/primary source URLs and the claims they support.

## Evidence labels

- **documented** — explicitly provided by official framework documentation or first-party project documentation.
- **first-party add-on** — maintained in the framework's official ecosystem but installed/configured separately.
- **external integration** — requires an independently selected package or service.
- **not in core** — not provided by the framework core; do not infer that it is impossible.
- **unmeasured** — no experiment has produced an observation.

A documentation feature is not evidence that an agent can discover, correctly configure, debug, or operate it.

## Experimental status (2026-11-30)

| Evidence tier | Status |
|---|---|
| Official-source feature inventory | Initial matrix recorded; needs version-pinned source audit |
| Reproducible task and measurement protocol | Defined in `protocol.md` |
| Public HTTP contract probe | Implemented; its own transport tests are deterministic fixtures only |
| Reference applications / exact dependency locks | Not yet implemented |
| Black-box conformance runs across >=3 ecosystems | Not yet run |
| Agent traces, token/tool-call/cost measurements | Not yet run |
| Failure corpus and repair-loop analysis | Not yet run |
| Comparative conclusions / framework ranking | Not available |

Do not mark Issue #3 complete until the missing experimental tiers are filled with exact-head evidence. In particular, do not convert the source matrix into a measured score.

## Interpretation guardrails

1. Compare equivalent observable behavior, not framework-specific code length or tutorial convenience.
2. Keep framework core, official first-party integrations, and third-party packages separately attributed.
3. Do not compare one candidate with a production database/queue while another uses in-memory fakes.
4. Keep model/provider/tool policy and hidden acceptance assertions identical across arms.
5. Preserve every failed, timed-out, incomplete, and infrastructure-invalid trial.
6. Do not report a winner from a single run, CI smoke test, or feature count.
7. Do not add any candidate framework to Agent Native runtime or product dependencies.


## Lock materialization and clean-room smoke

The E-012 workflow generates dependency and immutable OCI image locks first. On an owner-approved same-repository PR carrying the `allow-automation-commits` label and the maintainer-directed AI marker, a narrowly scoped `github-actions[bot]` job may commit only those six generated lock files to the PR branch. The workflow then checks out that updated head and runs the five-framework clean-room smoke matrix. Without the per-PR label, it leaves generated locks as workflow artifacts and makes no conformance claim.
