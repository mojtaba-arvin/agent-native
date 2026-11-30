# Go v0.1 scaffold — not Attempt 2

This package is a declaration-only preparation artifact for the future Go
candidate. It mirrors the Rust v0.1 interface boundary and the frozen lifecycle
state vocabulary so the Go work can begin from a stable shape after Rust
Attempt 1 is complete.

No Go runtime implementation has started. This directory intentionally has no
HTTP router, token verifier, principal resolver implementation, authorization
policy, validator, handler, PostgreSQL adapter, lifecycle processor, or
conformance tests. It must not be used as candidate evidence.

Do not implement this package as Attempt 2 until Rust Attempt 1 has passed its
complete DoD and the Protocol Owner authorizes the Go attempt. Any semantic
difference discovered later must be resolved against the existing spec and
governance rules; this scaffold does not amend the spec.
