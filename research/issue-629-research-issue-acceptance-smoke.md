# Research issue acceptance smoke — #629

## Purpose

Exercise the trusted research-issue resolver against the exact child issue reference used by the formerly failing contributor workflow.

## Exact reference under test

`Research issue: #556`

Issue #556 is an open `kind:research` issue. The trusted resolver must accept it through the Issues API and confirm through the Pulls API that the same number is not a pull request.

## Test coverage

The companion test invokes the production resolver with deterministic API doubles and verifies:

- valid issue #556 is accepted;
- an actual pull request number is rejected;
- a missing issue is reported as not found;
- non-404 API failures are surfaced rather than misclassified.

This is a resolver regression test. The PR's task-acceptance workflow is the end-to-end proof that the PR body reference is parsed and resolved using the trusted base checkout.

## Evidence boundary

The smoke test does not alter repository protections, grant mutation capabilities, or claim that the Rust/Go supervisor work in #556 is complete.
