# Research acceptance import isolation

## Observed failure

Python's `unittest discover -s <test-root>` prepends the selected test root to `sys.path`. When the selected root is `experiments/e001/prototype`, its disposable command-line module `agent_native.py` can win import resolution over the installable package under `src/agent_native`.

The resulting failures are import-root errors, not evidence that the package implementation or the changed research tests are incorrect. The observed failures included both a missing `agent_native` package and resolution to a non-package prototype module.

## Corrective invariant

For every isolated Python test-root process:

1. Resolve the repository's `src/agent_native` package, when present.
2. Put `src` first on the interpreter import path.
3. Import the package before unittest discovery can prepend a test root.
4. Verify the imported package's origin is inside the expected `src/agent_native` directory.
5. Discover and run the selected tests in that same fresh interpreter.

A separate interpreter per root prevents one suite's import cache or path changes from contaminating another suite.

## Trust boundary

The acceptance workflow continues to select suites and load its acceptance helpers from the trusted base checkout. Only the test suite under evaluation executes from the pull-request checkout. This change does not load PR-controlled acceptance oracles, alter task classification, skip test roots, or change expected outcomes.

## Regression model

The regression fixture deliberately places both of these paths in one temporary repository:

- `src/agent_native/__init__.py`, representing the installable package.
- `experiments/e001/prototype/agent_native.py`, representing the colliding prototype module.

A test discovered from the prototype directory must import the package and verify its origin. The test fails if the prototype module shadows the package.

## Evidence boundary

The regression establishes deterministic import-root selection. It does not claim that every Python test suite, package integration, or external acceptance workflow has passed; those claims require exact-head CI evidence from the relevant PRs.
