# E-005 untrusted inspection-output isolation

**Issue:** #13  
**Implementation:** `experiments/e005/interface.py`  
**Regression coverage:** `experiments/e005/test_interface.py`

## Finding

The in-process reference dispatcher returned nested dictionaries from its trusted service IR and tool catalog directly to callers. Although the normal stdio/JSON transport serializes responses, direct in-process callers could mutate those Python objects and thereby mutate the dispatcher's trusted state without using proposal, validation, or authorization paths.

## Change

- Deep-copy full operation details returned by `service.inspect`.
- Deep-copy service metadata and type declarations returned by service-level inspection.
- Deep-copy tool definitions returned by `interface.describe`.
- Add adversarial tests that mutate returned operation effects/capabilities, service metadata, and tool schemas, then verify the trusted service revision, catalog, and subsequent validation remain unchanged.
- Add a forged-context negative control showing request context cannot enable the default-disabled apply callback or supply trusted authorization.

## Boundary

This closes an in-process object-aliasing path in the reference dispatcher. It does not authenticate remote callers, define human approval identity, or enable apply. The normal protocol remains proposal/validate/plan only; the apply callback remains disabled by default.
