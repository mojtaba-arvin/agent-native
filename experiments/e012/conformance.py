#!/usr/bin/env python3
"""Public E-012 black-box HTTP contract probe; never treats fixtures as framework evidence."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import asdict, dataclass
from typing import Any


@dataclass
class Check:
    name: str
    expected_status: int
    actual_status: int | None
    passed: bool
    detail: str


class Probe:
    def __init__(self, base_url: str, tokens: dict[str, str], run_id: str, timeout: float = 5.0):
        self.base_url = base_url.rstrip("/")
        self.tokens = tokens
        self.run_id = run_id
        self.timeout = timeout
        self.checks: list[Check] = []

    def request(
        self,
        name: str,
        method: str,
        path: str,
        expected_status: int,
        *,
        token: str | None = None,
        body: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any] | None:
        headers = {"Accept": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if body is not None:
            headers["Content-Type"] = "application/json"
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        data = json.dumps(body, separators=(",", ":"), allow_nan=False).encode() if body is not None else None
        req = urllib.request.Request(self.base_url + path, data=data, headers=headers, method=method)
        status: int | None = None
        payload: dict[str, Any] | None = None
        detail = ""
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as response:
                status = response.status
                raw = response.read(1024 * 1024 + 1)
        except urllib.error.HTTPError as exc:
            status = exc.code
            raw = exc.read(1024 * 1024 + 1)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            detail = f"transport_error:{type(exc).__name__}"
            raw = b""
        if len(raw) > 1024 * 1024:
            detail = "response_exceeded_1MiB"
        elif raw:
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    payload = parsed
                else:
                    detail = "response_not_json_object"
            except (UnicodeDecodeError, json.JSONDecodeError):
                detail = "response_not_valid_json"
        passed = status == expected_status and not detail
        if status != expected_status and not detail:
            detail = f"expected_{expected_status}_got_{status}"
        self.checks.append(Check(name, expected_status, status, passed, detail or ""))
        return payload if passed else None

    def run(self) -> dict[str, Any]:
        self.request("health", "GET", "/healthz", 200)
        self.request("unauthenticated_read", "GET", "/v1/items/e012-missing", 401)

        create_key = f"e012-{self.run_id}-create"
        create_body = {"title": "E-012 conformance item"}
        created = self.request(
            "create_item", "POST", "/v1/items", 201,
            token=self.tokens["tenant_a"], body=create_body, idempotency_key=create_key,
        )
        item_id = created.get("id") if created else None
        if not isinstance(item_id, str) or not item_id:
            self.checks.append(Check("create_duplicate", 201, None, False, "blocked: create did not return a string id"))
            self.checks.append(Check("create_conflicting_payload", 409, None, False, "blocked: create did not return a string id"))
            self.checks.append(Check("read_own_tenant", 200, None, False, "blocked: create did not return a string id"))
            self.checks.append(Check("read_other_tenant", 404, None, False, "blocked: create did not return a string id"))
            self.checks.append(Check("rebuild_forbidden", 403, None, False, "blocked: create did not return a string id"))
            self.checks.append(Check("rebuild_authorized", 202, None, False, "blocked: create did not return a string id"))
            self.checks.append(Check("rebuild_duplicate", 202, None, False, "blocked: create did not return a string id"))
        else:
            duplicate = self.request(
                "create_duplicate", "POST", "/v1/items", 201,
                token=self.tokens["tenant_a"], body=create_body, idempotency_key=create_key,
            )
            if duplicate and duplicate.get("id") != item_id:
                self.checks.append(Check("create_duplicate_identity", 201, 201, False, "duplicate returned a different id"))
            conflicting = self.request(
                "create_conflicting_payload", "POST", "/v1/items", 409,
                token=self.tokens["tenant_a"],
                body={"title": "conflicting payload"},
                idempotency_key=create_key,
            )
            own = self.request("read_own_tenant", "GET", f"/v1/items/{item_id}", 200, token=self.tokens["tenant_a"])
            if own and own.get("title") != create_body["title"]:
                self.checks.append(Check("read_own_tenant_content", 200, 200, False, "stored title mismatch"))
            self.request("read_other_tenant", "GET", f"/v1/items/{item_id}", 404, token=self.tokens["tenant_b"])
            self.request(
                "rebuild_forbidden", "POST", f"/v1/items/{item_id}/rebuild", 403,
                token=self.tokens["read_only"], body={},
                idempotency_key=f"e012-{self.run_id}-forbidden",
            )
            rebuild_key = f"e012-{self.run_id}-rebuild"
            rebuild = self.request(
                "rebuild_authorized", "POST", f"/v1/items/{item_id}/rebuild", 202,
                token=self.tokens["tenant_a"], body={}, idempotency_key=rebuild_key,
            )
            job_id = rebuild.get("job_id") if rebuild else None
            duplicate_job = self.request(
                "rebuild_duplicate", "POST", f"/v1/items/{item_id}/rebuild", 202,
                token=self.tokens["tenant_a"], body={}, idempotency_key=rebuild_key,
            )
            if rebuild and (not isinstance(job_id, str) or not job_id):
                self.checks.append(Check("rebuild_job_identity", 202, 202, False, "missing string job_id"))
            if rebuild and duplicate_job and duplicate_job.get("job_id") != job_id:
                self.checks.append(Check("rebuild_duplicate_identity", 202, 202, False, "duplicate returned a different job_id"))

        self.request("missing_title", "POST", "/v1/items", 400, token=self.tokens["tenant_a"], body={},
                     idempotency_key=f"e012-{self.run_id}-missing")
        self.request("unknown_field", "POST", "/v1/items", 400, token=self.tokens["tenant_a"],
                     body={"title": "bad", "unexpected": True},
                     idempotency_key=f"e012-{self.run_id}-unknown")

        return {
            "schema_version": 1,
            "experiment": "E-012",
            "run_id": self.run_id,
            "base_url": self.base_url,
            "probe_kind": "public_black_box_contract_only",
            "started_unix_seconds": int(time.time()),
            "checks": [asdict(item) for item in self.checks],
            "passed": sum(item.passed for item in self.checks),
            "failed": sum(not item.passed for item in self.checks),
            "status": "passed" if self.checks and all(item.passed for item in self.checks) else "failed",
        }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default=os.environ.get("E012_BASE_URL"), required=os.environ.get("E012_BASE_URL") is None)
    parser.add_argument("--run-id", default=uuid.uuid4().hex)
    parser.add_argument("--timeout", type=float, default=5.0)
    parser.add_argument("--output", default="-")
    args = parser.parse_args()
    tokens = {
        "tenant_a": os.environ.get("E012_TOKEN_TENANT_A", ""),
        "tenant_b": os.environ.get("E012_TOKEN_TENANT_B", ""),
        "read_only": os.environ.get("E012_TOKEN_READ_ONLY", ""),
    }
    missing = [key for key, value in tokens.items() if not value]
    if missing:
        parser.error("missing required token environment variables: " + ", ".join(missing))
    if args.timeout <= 0 or args.timeout > 60:
        parser.error("--timeout must be in (0, 60]")
    result = Probe(args.base_url, tokens, args.run_id, args.timeout).run()
    rendered = json.dumps(result, indent=2, sort_keys=True) + "\n"
    if args.output == "-":
        sys.stdout.write(rendered)
    else:
        with open(args.output, "x", encoding="utf-8") as handle:
            handle.write(rendered)
    return 0 if result["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
