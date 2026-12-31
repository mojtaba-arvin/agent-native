# E-001 follow-up: backward-compatible optional query input

This follow-up extends the Catalog contract without changing the existing required path input, output record, create operation, authorization capability, or default behavior for existing clients.

## Contract change

Add one optional query input to `get_item`:

- `include_archived: Boolean from query optional`
- The only accepted wire values are lowercase `true` and `false`.
- Omission is equivalent to `false`.
- Repeated values or any other spelling are rejected as `InvalidInput`.
- Archived records remain hidden by default. They are returned only when the caller supplies `include_archived=true`.
- Archive state is repository metadata; it is not added to the `Item` response shape.

## Compatibility invariants

1. Existing clients can continue calling `GET /items/{id}` without a query string.
2. Non-archived items remain readable exactly as before.
3. The existing `Item` output and `create_item` request are unchanged.
4. Existing required input fields remain required; only query inputs may be marked optional.
5. The original `catalog.an` and `catalog.ir.json` fixtures remain byte-for-byte unchanged. The follow-up has separate textual and structured fixtures.
6. The Go and Rust baselines retain their existing `GetItem` / `get_item` methods as wrappers for the default behavior and expose an explicit options method for the new query semantics.

## Acceptance

- Parser emits `optional: true` only for the new query input.
- IR validation rejects non-boolean optional metadata and optional non-query inputs.
- The reference runtime accepts omitted/true/false values and rejects invalid or repeated Boolean query values.
- Archived items are hidden by default and visible only with `include_archived=true`.
- Go and Rust baselines demonstrate the same compatibility and visibility behavior.
- All existing E-001 tests continue to pass.
