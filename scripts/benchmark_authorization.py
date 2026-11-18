"""W5.4: Python authorization guard overhead, with no live verifier or network.

Run from the repository root: python -m scripts.benchmark_authorization
"""

from __future__ import annotations

import argparse
import json
import math
import os
import platform
import statistics
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from portauth_chain.authorization import authorize
from portauth_chain.fixtures import build_valid_chain, payment_context
from portauth_chain.keys import KEY_NAMES, generate_private_jwk, kid_for
from portauth_chain.profiles import AGENTS, DEMO_CONTEXT, request_context

THRESHOLD_MS = 50.0
# Pre-serialized once. JSON parsing and interpretation still happen in authorize.
RESPONSE = json.dumps({
    "decision": "allow", "auditRecordId": "00000000-0000-4000-8000-000000000001",
    "chainDepth": 3, "constraintResults": [
        {"field": field, "pass": True} for field in (
            "vendorRef", "amount", "authorizationContext.poId", "authorizationContext.lineId",
            "authorizationContext.originalPrice", "authorizationContext.currency",
            "priceIncreasePct", "journalCode")],
    "statefulResults": [], "localPolicyApplied": False,
}).encode()


class TimedVerifier:
    """Time the entire stub transport boundary, including response consumption."""

    status = 200

    def __init__(self, clock):
        self.clock = clock
        self.start = None
        self.end = None

    def __call__(self, http_request, timeout):
        self.start = self.clock()
        return self

    def __enter__(self):
        return self

    def read(self):
        return RESPONSE

    def __exit__(self, *exc):
        self.end = self.clock()
        return False


def measure_call(arguments, *, clock=time.perf_counter_ns):
    stub = TimedVerifier(clock)  # setup is outside the outer timer
    start = clock()
    result = authorize(**arguments, opener=stub)
    end = clock()
    # Assertions and sample bookkeeping are outside the timed authorization call.
    if not result.allowed or result.decision_id != "00000000-0000-4000-8000-000000000001":
        raise RuntimeError("Benchmark did not exercise the expected allow path")
    if stub.start is None or stub.end is None or not start <= stub.start <= stub.end <= end:
        raise RuntimeError("Invalid verifier timing boundary")
    total = end - start
    verifier = stub.end - stub.start
    return {"total_ns": total, "verifier_ns": verifier, "guard_ns": total - verifier}


def summarize(samples):
    if not samples or any(type(n) is not int or n < 0 for n in samples):
        raise ValueError("Samples must be nonnegative integer nanoseconds")
    ordered = sorted(samples)
    return {
        "count": len(samples), "average_ms": statistics.mean(samples) / 1_000_000,
        "median_ms": statistics.median(samples) / 1_000_000,
        "p95_ms": ordered[math.ceil(0.95 * len(samples)) - 1] / 1_000_000,
        "maximum_ms": ordered[-1] / 1_000_000, "minimum_ms": ordered[0] / 1_000_000,
        "passed": ordered[-1] <= THRESHOLD_MS * 1_000_000,
    }


def run_case(arguments, *, calls=100, warmup=20, clock=time.perf_counter_ns):
    if calls < 100 or warmup < 0:
        raise ValueError("At least 100 measured calls and nonnegative warmup required")
    for _ in range(warmup):
        measure_call(arguments, clock=clock)
    samples = [measure_call(arguments, clock=clock) for _ in range(calls)]
    credentials = arguments["credentials"]
    tokens = [credentials] if isinstance(credentials, str) else credentials
    return {
        "credential_count": len(tokens), "credential_bytes": sum(len(t.encode()) for t in tokens),
        "operation": arguments["operation"], "samples": samples,
        "statistics": summarize([s["guard_ns"] for s in samples]),
    }


def workloads():
    # Real ES256 JWTs from the existing profiles; no persistent keys or credentials.
    signers = {name: generate_private_jwk(kid_for(name)) for name in KEY_NAMES}
    tokens = build_valid_chain(signers, DEMO_CONTEXT, datetime.now(timezone.utc), bill_id="42")

    def arguments(chain, presenter, context, name):
        context = dict(context)
        return dict(
            credentials=chain,
            presenter_id=presenter,
            operation=context.pop("action"),
            resource=context.pop("resource"),
            context=context,
            idempotency_key="w5.4-overhead-" + name,
            engine_url="http://verifier.invalid",
        )

    purchase = request_context(
        DEMO_CONTEXT, "purchase_order:write_line",
        vendorRef="V-VENDOR", amount=7000.0, priceIncreasePct=4.9,
    )
    bill = request_context(
        DEMO_CONTEXT, "vendor_bill:post",
        vendorRef="V-VENDOR", amount=7000.0, priceIncreasePct=4.9, billId="42",
    )
    payment = payment_context(DEMO_CONTEXT)
    payment["billId"] = "42"
    return {
        # Preserve the two historical names so existing report consumers do not break.
        "single": arguments(tokens[0], AGENTS["coordinator"], purchase, "single"),
        "two_delegations": arguments(tokens[:3], AGENTS["ap"], bill, "two-delegations"),
        "delegated_chain": arguments(tokens, AGENTS["payments"], payment, "delegated-chain"),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--calls", type=int, default=100)
    parser.add_argument("--warmup", type=int, default=20)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    if args.calls < 100 or args.warmup < 0:
        parser.error("--calls must be >= 100 and --warmup must be >= 0")
    prepared = workloads()
    cases = {name: run_case(arguments, calls=args.calls, warmup=args.warmup)
             for name, arguments in prepared.items()}
    info = time.get_clock_info("perf_counter")
    revision = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    report = {
        "scope": "Python authorize guard only; deterministic stub, no live PortAuth or Odoo",
        "recorded_at_utc": datetime.now(timezone.utc).isoformat(), "source_revision": revision,
        "environment": {"python": sys.version, "platform": platform.platform(),
                        "machine": platform.machine(), "processor": platform.processor(),
                        "logical_cpu_count": os.cpu_count(), "timer": info.implementation,
                        "timer_resolution_seconds": info.resolution, "timer_monotonic": info.monotonic},
        "methodology": {"formula": "guard_ns = total_ns - verifier_ns",
                        "verifier_interval": "opener entry through response context-manager exit",
                        "warmup_calls_per_case": args.warmup, "measured_calls_per_case": args.calls,
                        "p95": "nearest rank: sorted[ceil(0.95 * count) - 1]",
                        "threshold_ms": THRESHOLD_MS, "acceptance_statistic": "maximum",
                        "response_bytes": len(RESPONSE)},
        "cases": cases, "passed": all(c["statistics"]["passed"] for c in cases.values()),
    }
    rendered = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.write_text(rendered, encoding="utf-8")
    for name, case in cases.items():
        print(name + ": " + json.dumps(case["statistics"]))
    if not args.output:
        print(rendered)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
