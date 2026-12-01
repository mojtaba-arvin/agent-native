# Research acceptance import isolation

## Observed failure

Python's `unittest discover -s <test-root>` prepends the selected test root to `sys.path`. When the selected root is `experiments/e001/prototype`, its disposable command-line module `agent_native.py` can win import resolution over the installable package under `src/agent_native`.

The resulting failures are import-root errors, not evidence that the package implementation or the changed research tests are incorrect. The observed failures included both a missing `agent_native` package and resolution to a non-package prototype module. A separate package-surface test uses `python -I`, which intentionally ignores `PYTHONPATH` and the working directory. Installing into the system interpreter can also fall back to the runner user's site-packages, which isolated mode ignores.

## Corrective invariant

For every isolated Python test-root process:

1. If `pyproject.toml` and `src/agent_native` exist, create a temporary virtual environment with system site packages enabled.
2. Install the project editable into that venv with `pip install --no-deps -e .`; do not install project runtime dependencies.
3. Run each selected test root with that venv's Python executable, so child processes using `sys.executable -I` see the installed package in the venv site-packages.
4. Put `src` first on each test interpreter's import path.
5. Import the package before unittest discovery can prepend a test root.
6. Verify the imported package's origin is inside the expected `src/agent_native` directory.

A separate interpreter per root prevents one suite's import cache or path changes from contaminating another suite.

## Trust boundary

The acceptance workflow continues to select suites and load its acceptance helpers from the trusted base checkout. Only the test suite under evaluation executes from the pull-request checkout. Package installation builds the project under test using its declared build metadata, without installing runtime dependencies. This change does not load PR-controlled acceptance oracles, alter task classification, skip test roots, or change expected outcomes.

## Regression model

The regression fixture deliberately places both of these paths in one temporary repository:

- `src/agent_native/__init__.py`, representing the installable package.
- `experiments/e001/prototype/agent_native.py`, representing the colliding prototype module.

A test discovered from the prototype directory must import the package and verify its origin. A separate runner test verifies that the package is installed in a temporary venv and that isolated test processes use that venv's Python executable.

## Evidence boundary

These tests establish deterministic package installation and import-root selection. External package-level acceptance remains dependent on exact-head task-acceptance results.
