# Research acceptance test-discovery contract

**Issue:** #453  
**Implementation:** `.github/workflows/task-acceptance.yml` and `scripts/run_research_test_suites.py`

The research acceptance workflow runs Python unittest discovery only for changed Python test files. Native Go, Rust, and BEAM source/test paths are classified separately and are covered by their corresponding native build/test workflows; they are never passed to Python unittest discovery.

The helper fails closed when changed paths contain neither Python tests nor recognized native source/test files. For mixed changes, it runs Python test roots and reports native files for the native CI jobs. For native-only changes, it reports that no Python roots exist and exits successfully so the native workflow—not an empty Python discovery run—determines the native test result.

Deterministic tests cover Python-only, Go-only, Rust-only, mixed, and documentation-only path sets.

This is a test-discovery correction, not a weakening of test requirements: native code must still pass native CI, Python tests still run when present, and documentation-only research changes remain rejected.
