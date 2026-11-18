"""Measure live PortAuth verification for the three proposal chain shapes.

This is deliberately separate from ``benchmark_authorization``: the existing
script is a deterministic Python guard microbenchmark, while this script
includes HTTP, signature/link verification, constraint evaluation and response
parsing against a running engine.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from portauth_chain.authorization import authorize
from portauth_chain.tokens import decode_unverified


def _constraint(claims, field):
    matches = [item for item in claims.get("constraints", []) if item.get("field") == field]
    if len(matches) != 1:
        raise ValueError(f"credential must contain exactly one {field} constraint")
    return matches[0]


def _exact(claims, field):
    item = _constraint(claims, field)
    if item.get("matchType") != "exact" or not isinstance(item.get("pattern"), str):
        raise ValueError(f"{field} must be an exact string constraint")
    return item["pattern"]


def _allowed(claims, field):
    item = _constraint(claims, field)
    values = item.get("allowed")
    if not isinstance(values, list) or not values or not isinstance(values[0], str):
        raise ValueError(f"{field} must contain an allowed value")
    return values[0]


def _limit(claims, field):
    value = _constraint(claims, field).get("value")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} must contain a numeric value")
    return min(float(value), 1.0)


def load_chain(path):
    body = json.loads(Path(path).read_text(encoding="utf-8"))
    chain = body.get("credentials") if isinstance(body, dict) else body
    if not isinstance(chain, list) or len(chain) != 4 or any(not isinstance(token, str) for token in chain):
        raise ValueError("chain file must contain exactly four compact credentials")
    return chain


def workloads(chain):
    claims = [decode_unverified(token) for token in chain]
    root, _, ap, payments = claims
    authorization = {
        "poId": _exact(root, "authorizationContext.poId"),
        "lineId": _exact(root, "authorizationContext.lineId"),
        "originalPrice": _constraint(root, "authorizationContext.originalPrice")["value"],
        "currency": _allowed(root, "authorizationContext.currency"),
    }
    common = {
        "vendorRef": _allowed(root, "vendorRef"),
        "amount": _limit(root, "amount"),
        "authorizationContext": authorization,
        "priceIncreasePct": 0.0,
    }
    bill_id = _exact(ap, "billId")
    resource = f"/purchase-orders/{authorization['poId']}/lines/{authorization['lineId']}"
    return {
        "single": dict(credentials=chain[0], presenter_id=root["sub"],
                       operation="purchase_order:write_line", resource=resource, context=dict(common)),
        "two_delegations": dict(credentials=chain[:3], presenter_id=ap["sub"],
                                operation="vendor_bill:post", resource=f"/vendor-bills/{bill_id}",
                                context={**common, "billId": bill_id}),
        "delegated_chain": dict(credentials=chain, presenter_id=payments["sub"],
                                operation="vendor_payment:register",
                                resource=f"/vendor-bills/{bill_id}/payments",
                                context={**common, "billId": bill_id,
                                         "journalCode": _allowed(payments, "journalCode")}),
    }


def summarize(samples):
    ordered = sorted(samples)
    if not ordered:
        raise ValueError("at least one sample is required")
    rank = max(0, (95 * len(ordered) + 99) // 100 - 1)
    return {
        "count": len(ordered),
        "average_ms": statistics.mean(ordered) / 1_000_000,
        "median_ms": statistics.median(ordered) / 1_000_000,
        "p95_ms": ordered[rank] / 1_000_000,
        "maximum_ms": ordered[-1] / 1_000_000,
        "minimum_ms": ordered[0] / 1_000_000,
    }


def run_case(arguments, *, engine_url, calls, warmup, clock=time.perf_counter_ns):
    def invoke(sequence):
        start = clock()
        result = authorize(**arguments, engine_url=engine_url,
                           idempotency_key=f"live-benchmark-{sequence}-{start}")
        elapsed = clock() - start
        if not result.allowed or not result.decision_id:
            raise RuntimeError(f"live benchmark was not permitted ({result.error or 'no decision'})")
        return elapsed

    for sequence in range(warmup):
        invoke("warmup-" + str(sequence))
    samples = [invoke(str(sequence)) for sequence in range(calls)]
    credentials = arguments["credentials"]
    tokens = [credentials] if isinstance(credentials, str) else credentials
    return {
        "credential_count": len(tokens),
        "credential_bytes": sum(len(token.encode()) for token in tokens),
        "operation": arguments["operation"],
        "samples_ns": samples,
        "statistics": summarize(samples),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chain", type=Path, required=True,
                        help="JSON file containing one active root+d1+d2+d3 chain")
    parser.add_argument("--engine-url", default=os.environ.get("PORTAUTH_ENGINE_URL", "http://127.0.0.1:3200"))
    parser.add_argument("--calls", type=int, default=100)
    parser.add_argument("--warmup", type=int, default=20)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    if args.calls < 1 or args.warmup < 0:
        parser.error("--calls must be positive and --warmup must be nonnegative")
    try:
        prepared = workloads(load_chain(args.chain))
        cases = {name: run_case(value, engine_url=args.engine_url, calls=args.calls, warmup=args.warmup)
                 for name, value in prepared.items()}
    except (OSError, ValueError, RuntimeError) as exc:
        parser.error(str(exc))
    revision = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    report = {
        "scope": "Live PortAuth engine HTTP verification; excludes Odoo mutation and evidence persistence",
        "recorded_at_utc": datetime.now(timezone.utc).isoformat(),
        "source_revision": revision,
        "environment": {"python": sys.version, "platform": platform.platform(), "machine": platform.machine()},
        "methodology": {"warmup_calls_per_case": args.warmup, "measured_calls_per_case": args.calls},
        "cases": cases,
    }
    rendered = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.write_text(rendered, encoding="utf-8")
    else:
        print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
