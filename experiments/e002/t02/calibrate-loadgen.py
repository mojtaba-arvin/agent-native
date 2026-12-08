#!/usr/bin/env python3
"""Calibrate the Go generator against a local stub; this is not candidate capacity evidence."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import resource
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parents[3]
E002 = ROOT / "experiments" / "e002"
sys.path.insert(0, str(E002))
from v01_workload import generate_schedule, load_spec  # noqa: E402


class StubHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "T02CalibrationStub/1"

    def log_message(self, _format: str, *_args: object) -> None:
        return

    def send_json(self, status: int, payload: dict[str, object]) -> None:
        body = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        request_id = str(uuid.uuid4())
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Request-ID", request_id)
        self.send_header("X-Trace-ID", self.headers.get("X-Trace-ID", ""))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True
        self.server.request_count += 1  # type: ignore[attr-defined]

    def do_GET(self) -> None:
        authorization = self.headers.get("Authorization", "")
        if "gate5-limited" in authorization or "gate5-tenant-b" in authorization:
            self.send_json(403, {"request_id": "stub", "error": {"code": "FORBIDDEN"}})
            return
        item_id = self.path.rsplit("/", 1)[-1]
        self.send_json(200, {"request_id": "stub", "data": {"id": item_id}})

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        if length:
            self.rfile.read(length)
        if self.path == "/control/validate-plan":
            self.send_json(200, {"request_id": "stub", "data": {"valid": True}})
        elif self.path == "/items/rebuild":
            self.send_json(202, {"request_id": "stub", "data": {"job_id": str(uuid.uuid4())}})
        else:
            self.send_json(404, {"request_id": "stub", "error": {"code": "NOT_FOUND"}})


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_inputs(directory: Path, seed: str, count: int, item_ids: list[str]) -> tuple[Path, Path]:
    spec = load_spec()
    schedule = generate_schedule(count, seed=seed, spec=spec)
    schedule_path = directory / "schedule.json"
    schedule_path.write_text(json.dumps({"spec_id": spec["spec_id"], "seed": seed, "request_count": count, "schedule": schedule}, sort_keys=True, separators=(",", ":")) + "\\n", encoding="utf-8")
    fixtures_path = directory / "fixtures.json"
    fixtures_path.write_text(json.dumps({"item_ids": item_ids}, sort_keys=True, separators=(",", ":")) + "\\n", encoding="utf-8")
    return schedule_path, fixtures_path


def run_phase(binary: Path, base_url: str, directory: Path, seed: str, count: int, item_ids: list[str], rate: int) -> dict[str, object]:
    directory.mkdir(parents=True, exist_ok=True)
    schedule_path, fixtures_path = write_inputs(directory, seed, count, item_ids)
    output = directory / "load"
    command = [str(binary), "--schedule", str(schedule_path), "--fixtures", str(fixtures_path),
               "--base-url", base_url, "--rate", str(rate), "--concurrency", "32",
               "--timeout", "2s", "--output", str(output)]
    result = subprocess.run(command, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False, timeout=180)
    (directory / "generator.log").write_text(result.stdout, encoding="utf-8")
    if result.returncode != 0:
        raise RuntimeError(f"calibration_generator_failed:{result.returncode}:{result.stdout[-1000:]}")
    return json.loads((output / "summary.json").read_text(encoding="utf-8"))


def percentile(values: list[float], quantile: float) -> float:
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int((len(ordered) - 1) * quantile + 0.999999)))
    return ordered[index]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=Path("/opt/t02/bin/t02-openloop"))
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--rate", type=int, default=200)
    parser.add_argument("--warmup", type=int, default=250)
    parser.add_argument("--requests", type=int, default=5000)
    args = parser.parse_args()
    if (args.rate, args.warmup, args.requests) != (200, 250, 5000):
        raise ValueError("load-generator calibration envelope is fixed at 200 rps / 250 warmup / 5000 measured")
    if not args.binary.is_file():
        raise FileNotFoundError(args.binary)
    output = args.output_dir.resolve()
    output.mkdir(parents=True, exist_ok=False)
    item_ids = [str(uuid.UUID(int=index + 1)) for index in range(250)]
    server = ThreadingHTTPServer(("127.0.0.1", 18080), StubHandler)
    server.daemon_threads = True
    server.request_count = 0  # type: ignore[attr-defined]
    thread = threading.Thread(target=server.serve_forever, name="t02-calibration-stub", daemon=True)
    thread.start()
    start_wall = time.monotonic()
    child_before = resource.getrusage(resource.RUSAGE_CHILDREN)
    self_before = resource.getrusage(resource.RUSAGE_SELF)
    try:
        warm = run_phase(args.binary.resolve(), "http://127.0.0.1:18080", output / "warmup",
                         "t02-loadgen-calibration:warmup", args.warmup, item_ids, args.rate)
        measured = run_phase(args.binary.resolve(), "http://127.0.0.1:18080", output / "measured",
                             "t02-loadgen-calibration:measured", args.requests, item_ids, args.rate)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
    wall_seconds = time.monotonic() - start_wall
    child_after = resource.getrusage(resource.RUSAGE_CHILDREN)
    self_after = resource.getrusage(resource.RUSAGE_SELF)
    counters = measured["counters"]
    if counters.get("offered") != args.requests or counters.get("admitted") != args.requests or counters.get("completed") != args.requests:
        raise RuntimeError(f"calibration_accounting_mismatch:{counters}")
    if counters.get("dropped") or counters.get("timed_out") or counters.get("rejected"):
        raise RuntimeError(f"calibration_drops_or_timeouts:{counters}")
    if server.request_count != args.warmup + args.requests:
        raise RuntimeError(f"stub_request_count_mismatch:{server.request_count}")
    trace = output / "measured" / "load" / "raw_trace.jsonl"
    latencies = [float(json.loads(line)["latency_ms"]) for line in trace.read_text(encoding="utf-8").splitlines()]
    result = {
        "schema_version": 1,
        "status": "pass",
        "measurement_class": "load_generator_calibration_only_not_candidate_capacity",
        "rate_rps": args.rate,
        "concurrency": 32,
        "warmup_requests": args.warmup,
        "measured_requests": args.requests,
        "warmup_counters": warm["counters"],
        "measured_counters": counters,
        "stub_server_requests": server.request_count,
        "latency_ms": {"p50": percentile(latencies, .50), "p95": percentile(latencies, .95),
                       "p99": percentile(latencies, .99), "max": max(latencies), "mean": mean(latencies)},
        "generator_child_cpu_seconds": (child_after.ru_utime + child_after.ru_stime) - (child_before.ru_utime + child_before.ru_stime),
        "calibration_process_cpu_seconds": (self_after.ru_utime + self_after.ru_stime) - (self_before.ru_utime + self_before.ru_stime),
        "wall_seconds": wall_seconds,
        "schedule_sha256": digest(output / "measured" / "schedule.json"),
        "fixture_sha256": digest(output / "measured" / "fixtures.json"),
        "trace_sha256": digest(trace),
        "host": {"platform": platform.platform(), "machine": platform.machine(), "logical_cpus": os.cpu_count()},
    }
    (output / "calibration.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\\n", encoding="utf-8")
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:  # noqa: BLE001
        print(f"T02 load-generator calibration failed: {type(error).__name__}: {error}", file=sys.stderr)
        raise SystemExit(1)
