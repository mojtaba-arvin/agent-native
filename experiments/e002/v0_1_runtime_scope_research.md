# v0.1 Runtime Scope Research Note

**Classification:** research artifact, not a benchmark result or preregistration  
**Status:** scope alignment only; T02 remains No Selection

## Research question

Which runtime implementations are eligible for the v0.1 service-runtime decision, and which execution substrates belong to later complementary research?

## Observed repository contracts

- `docs/T02_SLO_AND_RUNTIME.md` defines the official v0.1 pair as Rust/Tokio + Hyper and Go/net/http.
- T02's registered workload is the authenticated control plane with 60% authorized reads, 20% validate/plan, 10% durable job admission, and 10% expected denial.
- T02's registered host envelope and hard gates remain authoritative. Its weighted decision rule requires complete comparable evidence, a five-point margin, paired 95% bootstrap interval excluding zero, and no reversal under ±20% weight sensitivity.
- `docs/V1_PLAN.md` places WASI and BEAM out of scope until v0.1 ships.
- Issue #8 is the broader four-substrate exploration and is deferred from the v0.1 T02 decision.
- E-002 Issue #58 retains a broader four-candidate durable-adapter/conformance contract. That work is not the same decision as the v0.1 Rust/Go runtime selection.
- T32/#209 has an exhausted attempt budget and is not reusable. The fresh v0.1 workload successor is #483; the T02 cohort is #484.

## Scope conclusion

The v0.1 decision cohort must contain only Rust and Go. WASI P2 and BEAM are not equivalent peer candidates for the T02 score: WASI's security boundary includes a trusted host, while BEAM's differentiator is VM/OTP supervision and fault isolation. Their value should be tested as separately scoped complementary capabilities after v0.1 or under a new, explicit product requirement.

## Evidence still missing

No decision-grade T02 cohort is established by this note. The historical toy GET probe is not sufficient. The missing path is:

1. Accept the fresh matched Rust/Go product workload in #483.
2. Commit a new preregistration with the exact source SHA, command, 10 × 5,000 repetitions, host/cgroup configuration, thresholds, seed, and decision rule.
3. Run #484 on the controlled one-vCPU host with cgroup-v2 accounting and retain every raw trace and failed repetition.
4. Apply the unchanged T02/D-0015 hard gates and statistical decision rule.
5. Update D-0016 only if the evidence supports a selection; otherwise preserve No Selection.

## Non-claims

This note does not select Rust or Go, prove either candidate meets the registered SLO, complete E-002 #58, establish WASI/BEAM parity, or claim production readiness. It is not a preregistration and authorizes no benchmark execution.
