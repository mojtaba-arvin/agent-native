# M3 topology workflow dispatch correlation

The Gateway dispatch executor correlates a manual workflow dispatch with the exact target run by injecting a request identifier into the workflow input named by the request's `request_id_input` mapping. The target workflow must expose that injected value in its top-level `run-name`; merely accepting the dispatch inputs is not enough for reliable run attribution.

The M3 topology workflow now uses `inputs.gateway_request_id` as the leading run-name value for `workflow_dispatch` and falls back to `github.run_id` for push-triggered runs. The reserved correlation input is declared as an optional workflow input so GitHub exposes it to the run-name expression. Gateway's operation contract reserves that field: callers cannot include it in the ordinary dispatch `inputs` object, and the executor injects it through `request_id_input`. It is correlation metadata, never an authorization signal.

A static regression in `tests/test_m3_evaluator_workflow.py` checks the correlation expression and push fallback. This proves only the workflow contract at source level. A subsequent Gateway dispatch must still verify that the exact request ID appears in the actual run name before dispatch is considered successful.

This change does not add a model execution path, grant PostgreSQL access, or authorize the protected M3 cohort. The workflow remains restricted to the existing main-only topology-smoke and postgres-preflight modes.
