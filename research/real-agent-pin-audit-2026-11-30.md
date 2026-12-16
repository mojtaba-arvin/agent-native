# Real-agent pin audit research record

Date: 2026-11-30
Issue: #321
Implementation record: [governance audit](../docs/governance/real-agent-pin-audit-2026-11-30.md)

The historical squash follow-up PR #32 changed four E-007/E-010 files to use
the reachable squash commit `b85fda8a7a96f0a09ab80607f73e1829177a1213`.
That correction was valid for the historical one-cell Second Light and E-010
entry points, but it is not a reason to reset today's execution pins.

The current E-007 single-cell compatibility script delegates to the guarded
matched A-D factorial runner. The factorial runner binds to the checked-out
commit and is restricted to `research/reboot-core`; Issue #61 owns the cohort
and no model dispatch is part of this audit.

The current E-010 runner and dispatch manifest agree on
`a972418e5795a863a1435bf69cc6592e782c6abd`, a reachable commit containing
the repeated-inspection regression. This exact source pin is preserved.

The Granite 4.0 candidate manifest and lock retain observed model-manifest,
config and layer digests, quantization, runtime image digests, and bootstrap /
verification artifact provenance. They remain provisional, not qualified.
The M3 workflow rechecks those values against newly pulled artifacts and fails
closed on mismatch. The Dockerfile base-image lock and build dependency hashes
are separate, independently scoped locks.

Decision: no digest or lockfile update is justified. Only deterministic
consistency tests and this provenance record are added. No Ollama pull,
container image pull, paid request, or model workload was run.
