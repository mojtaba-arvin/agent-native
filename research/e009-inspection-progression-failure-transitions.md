# E-009 inspection progression failure transitions

**Research issue:** #325  
**Scope:** deterministic regression evidence for the existing bounded inspection progression repair state machine. This artifact does not change the production behavior or increase the repair budget.

## State-machine invariants

1. A failed operation-level inspection is not successful progress and must not erase the exact remaining-operation guidance.
2. The one-repair allowance is scoped to the exact remaining-operation set. Repeating the same no-progress state exhausts the allowance; genuine successful progress creates a new remaining set and permits one correction for that new set.
3. Inspecting a new base revision resets the no-progress repair state so a prior revision's exhausted allowance cannot poison a new revision.

## Executable evidence

`experiments/e009/test_inspection_progression_regressions.py` covers the invariants with:
- `test_failed_operation_inspection_does_not_advance_progress`
- `test_progress_allowance_is_scoped_to_remaining_operations`
- `test_new_base_revision_resets_no_progress_repair_state`

The tests are deterministic state-machine regressions. They do not claim model-quality improvement, production sandbox isolation, or live-agent acceptance.

## Limitations

This is bounded inspection-progression evidence only. Provider deadlines, cancellation, tool execution, and production isolation remain separate contracts and must not be inferred from these tests.
