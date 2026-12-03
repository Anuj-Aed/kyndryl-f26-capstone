"""Measure added authorization latency through role service, Odoo and PortAuth.

The harness uses non-mutating authorization previews for the three proposal
chain depths and pairs every preview with an administrator-only trusted-record
read.  The delta therefore includes the isolated agent hop, JSON-2 ingress,
credential verification, constraint evaluation and durable preview evidence,
but excludes the business mutation itself.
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
from uuid import uuid4

from agents.delegation_client import delegate, execute, isolated_mode
from simulation.clients import LiveBackend, http_json
from simulation.run import scenario_request
from simulation.seed import prepare
from simulation.validate import Dataset


def summarize(samples):
    if not samples or any(type(value) is not int for value in samples):
        raise ValueError("samples must be nonempty integer nanoseconds")
    ordered = sorted(samples)
    return {
        "count": len(ordered), "average_ms": statistics.mean(ordered) / 1_000_000,
        "median_ms": statistics.median(ordered) / 1_000_000,
        "p95_ms": ordered[math.ceil(0.95 * len(ordered)) - 1] / 1_000_000,
        "maximum_ms": ordered[-1] / 1_000_000, "minimum_ms": ordered[0] / 1_000_000,
    }


def baseline_call(namespace, stage, environ):
    key = environ.get("PORTAUTH_FINANCE_ADMIN_KEY", "")
    if not key:
        raise RuntimeError("PORTAUTH_FINANCE_ADMIN_KEY is required")
    url = environ.get("PORTAUTH_ODOO_URL", "http://127.0.0.1:8069").rstrip("/")
    database = environ.get("PORTAUTH_ODOO_DATABASE", "portauth_test")
    status, body = http_json(
        url + "/json/2/portauth.finance.scenario/benchmark_baseline",
        {"namespace": namespace, "stage": stage},
        {"Authorization": "Bearer " + key, "X-Odoo-Database": database})
    if status != 200 or body is not True:
        raise RuntimeError("Odoo benchmark baseline failed")


def measure_case(role, checkpoint, binding, proposal, chain, stage, *, calls, warmup, environ, clock=time.perf_counter_ns):
    totals, baselines, added = [], [], []

    def invoke(sequence, record):
        start = clock()
        baseline_call(binding["namespace"], stage, environ)
        baseline_ns = clock() - start
        key = f"benchmark:{binding['namespace']}:{stage}:{sequence}"
        start = clock()
        status, body = execute(role, {
            "checkpoint": checkpoint, "binding": binding, "proposal": proposal,
            "chain": list(chain), "key": key}, preview=True, environ=environ)
        total_ns = clock() - start
        if status != 200 or not isinstance(body, dict) or body.get("status") != "PERMIT":
            raise RuntimeError(f"{stage} protected preview was not permitted")
        if record:
            baselines.append(baseline_ns)
            totals.append(total_ns)
            added.append(total_ns - baseline_ns)

    for sequence in range(warmup):
        invoke("warmup-" + str(sequence), False)
    for sequence in range(calls):
        invoke(str(sequence), True)
    return {"credential_count": len(chain), "baseline": summarize(baselines),
            "protected": summarize(totals), "added": summarize(added)}


def run(*, calls=20, warmup=3, environ=None, run_id=None):
    env = os.environ if environ is None else environ
    if not isolated_mode(env):
        raise RuntimeError("all four isolated agent services are required")
    backend = LiveBackend(environ=env)
    metadata = backend.preflight()
    data = Dataset()
    namespace = run_id or ("latency-" + uuid4().hex[:16])
    request = scenario_request(data, "S01", namespace)
    binding = prepare(backend, request, metadata["audiences"])
    proposal = request["offer"]
    chain = [binding["root"]]
    cases = {}
    cases["single"] = measure_case(
        "coordinator", "amend", binding, proposal, chain, "single",
        calls=calls, warmup=warmup, environ=env)

    chain = delegate("coordinator", chain, product_id=binding["substitute_product_id"], environ=env)
    backend.register_chain(chain)
    amended = backend.perform("amend", binding, proposal, chain, "benchmark:" + namespace + ":setup:amend")
    if amended.status != "PERMIT" or amended.outcome != "committed":
        raise RuntimeError("benchmark setup could not amend the purchase order")

    chain = delegate("procurement", chain, bill_id=binding["bill_id"], environ=env)
    backend.register_chain(chain)
    cases["two_delegations"] = measure_case(
        "ap", "post", binding, proposal, chain, "two_delegations",
        calls=calls, warmup=warmup, environ=env)
    posted = backend.perform("post", binding, proposal, chain, "benchmark:" + namespace + ":setup:post")
    if posted.status != "PERMIT" or posted.outcome != "committed":
        raise RuntimeError("benchmark setup could not post the vendor bill")

    chain = delegate("ap", chain, environ=env)
    backend.register_chain(chain)
    cases["complete_chain"] = measure_case(
        "payments", "pay", binding, proposal, chain, "complete_chain",
        calls=calls, warmup=warmup, environ=env)
    return {"scope": "Isolated agent service + Odoo JSON-2 + live PortAuth + preview evidence",
            "recorded_at_utc": datetime.now(timezone.utc).isoformat(), "namespace": namespace,
            "cases": cases}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--calls", type=int, default=20)
    parser.add_argument("--warmup", type=int, default=3)
    parser.add_argument("--run-id")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    if args.calls < 1 or args.warmup < 0:
        parser.error("--calls must be positive and --warmup must be nonnegative")
    try:
        report = run(calls=args.calls, warmup=args.warmup, run_id=args.run_id)
    except RuntimeError as exc:
        parser.error(str(exc))
    report["source_revision"] = subprocess.run(
        ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    report["environment"] = {"python": sys.version, "platform": platform.platform(),
                             "machine": platform.machine()}
    rendered = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.write_text(rendered, encoding="utf-8")
    else:
        print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
