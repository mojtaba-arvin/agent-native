# Verified command and script execution

**Status:** Required operational control for assistant-authored repository instructions and externally executed commands.

## Purpose

Prevent commands from being generated from guessed filenames, stale conversation context, unverified branches, or incomplete understanding of a script's effects. A syntactically plausible URL is not evidence that the resource exists or is safe to execute.

## Mandatory pre-publication checks

Before presenting any command that downloads, invokes, installs, deletes, deploys, publishes, migrates, or otherwise changes state:

1. **Resolve the source of truth.** Identify the exact repository, path, and revision from live repository data. Do not infer a filename from naming conventions, README prose, prior answers, or a remembered path.
2. **Verify the exact reference.** Read the file at the exact branch, tag, or full commit SHA used in the command. A file on `main` does not prove that it exists at an older pinned SHA. For raw GitHub URLs, verify the exact `raw.githubusercontent.com/OWNER/REPO/FULL_SHA/PATH` target.
3. **Inspect the actual content.** Read the complete script or all relevant entry points and called helpers. Confirm the expected interpreter, dependencies, platform, arguments, network destinations, credentials, files, containers, and cleanup behavior.
4. **Classify effects.** State whether the command only downloads, validates, performs a read-only preflight, writes local state, contacts external services, publishes public artifacts, starts a benchmark/cohort, or deletes resources. Treat user-facing labels and filenames as untrusted descriptions; the code defines behavior.
5. **Separate stages.** Keep download, checksum verification, inspection, preflight, and state-changing execution distinct when the operation is consequential. Do not describe a full-run launcher as preflight-only. Require explicit confirmation for consequential stages and bind confirmation to the exact artifact/input digest where feasible.
6. **Validate the command itself.** Check quoting, shell compatibility, working-directory assumptions, pipeline failure propagation, temporary-file permissions, checksum verification, and failure cleanup. Prefer downloading to a private temporary file, verifying it, inspecting it, then invoking it as a separate command over `curl | bash`.
7. **Report evidence and limits.** Record the exact source URL, full revision, file path, content SHA-256 (or Git blob SHA), verification result, target platform, and actual execution scope. Never claim a test or remote check ran unless it did.

## Required failure behavior

- On HTTP 404, stop. Do not try plausible alternative filenames or silently switch branches. Re-check the exact repository, path, and revision against the live tree.
- If the exact source cannot be read, do not provide an executable command. Explain what could not be verified and ask for the missing source only if necessary.
- If script content or side effects cannot be fully inspected, do not label it safe, read-only, preflight-only, or harmless.
- A checksum proves byte identity, not author trust or semantic safety. Review content and provenance independently.
- Never let a successful download, shell syntax check, or checksum stand in for host prerequisites or successful application acceptance.

## T02 incident-specific guard

The T02 controlled-host entry point is `experiments/e002/t02/install-t02-host.sh`. At source revision `621c22a1a552203d4505f57dbb7269aec975ee82`, this file exists and its behavior is to download and verify the complete launcher Release bundle, then invoke `run-t02-complete.sh`. It is **not** a preflight-only installer. The exact file is pinned by the README command; the separate `install-host-preflight.sh` filename does not exist at that revision.

The T02 command is intended for a dedicated Linux amd64 controlled host. It may proceed to the measured cohort only after the launcher displays the frozen preregistration SHA and the operator explicitly enters the matching approval token. Do not tell an operator that the command merely checks prerequisites. macOS/Docker Desktop and GitHub Actions runners are not valid substitutes for this host contract.

## Review checklist

- [ ] Repository, path, and exact revision were read from live source.
- [ ] Exact URL resolves at that exact revision.
- [ ] Complete script and relevant helpers were inspected.
- [ ] Actual effects, credentials, network access, and cleanup are described.
- [ ] Platform and prerequisites are explicit.
- [ ] Download, integrity check, inspection, and execution are appropriately separated.
- [ ] Any consequential action has an explicit, digest-bound approval gate.
- [ ] The command was not inferred from memory or a guessed filename.
- [ ] Reported evidence corresponds to the exact source revision and artifact.
