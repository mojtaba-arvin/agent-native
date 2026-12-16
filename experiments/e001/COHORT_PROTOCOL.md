# E-001 randomized cohort tooling

This public tool creates a frozen randomized schedule and audits result records. It does not launch agents, provision providers, expose hidden acceptance tests, or certify evaluator custody.

Before scheduling, preregister exact model/provider revisions, runner version, task revisions, corpus and tool-policy SHA-256, environment image digest, context limit, attempt budget, random seed, oracle version, and intervention policy. The manifest must include exactly four arms: `dsl`, `structured_ir`, `go`, and `rust`, with at least 10 repetitions.

Generate and preserve the schedule before dispatch:

```sh
python experiments/e001/cohort.py schedule preregistration.json --output schedule.json
```

The same manifest and seed produce the same order. Each model/task/repetition block contains all four arms in a shuffled order. The schedule records manifest and schedule digests.

Analyze evaluator-produced records:

```sh
python experiments/e001/cohort.py analyze schedule.json trial-records.json --output analysis.json
```

Each record must match the frozen schedule and contain SHA-256 digests for raw trace and generated workspace. Duplicate/unknown trials and schedule drift are rejected. Infrastructure-invalid trials remain visible but are excluded from the eligible acceptance denominator. Missing token, cost, and timing telemetry remains null. Acceptance proportions include Wilson 95% intervals.

Tests: `python -m unittest experiments/e001/prototype/test_cohort.py -v`.

Execution remains gated on independently verified hidden-oracle custody, evaluator isolation, provider/model availability, runner/tool pins, and raw trace retention. This is preparation tooling, not benchmark evidence.