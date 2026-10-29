#!/usr/bin/env python3
"""Fail-closed procurement substitution demo backed by PortAuth."""

from __future__ import annotations

import argparse
import copy
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from portauth_chain.authorization import authorize


ACTION = "purchase_order:substitute"
PRESENTER_ID = "agent:procurement-demo-001"
DEFAULT_ENGINE_URL = "http://127.0.0.1:3200"
DEFAULT_CREDENTIAL_FILE = Path(".portauth/demo-credential.jwt")

SAMPLE_ORDER: dict[str, Any] = {
    "id": "PO-1001",
    "status": "draft",
    "item": {
        "description": "Standard keyboard",
        "unitPrice": 50.00,
    },
}


class PortAuthError(RuntimeError):
    """PortAuth could not provide a usable authorization decision."""


@dataclass(frozen=True)
class SubstitutionResult:
    allowed: bool
    order: dict[str, Any]
    explanation: str


class PortAuthClient:
    """Minimal HTTP client for PortAuth's single-credential evaluation API."""

    def __init__(self, engine_url: str = DEFAULT_ENGINE_URL, timeout: float = 5.0):
        self.evaluate_url = f"{engine_url.rstrip('/')}/evaluate"
        self.timeout = timeout

    def evaluate(
        self,
        credential: str,
        presenter_id: str,
        request_context: dict[str, Any],
    ) -> dict[str, Any]:
        context = dict(request_context)
        result = authorize(
            credentials=credential, presenter_id=presenter_id,
            operation=context.pop("action", None), resource=context.pop("resource", None),
            context=context, engine_url=self.evaluate_url.removesuffix("/evaluate"),
            timeout=self.timeout,
        )
        # Preserve the legacy client's exception contract; interpretation is shared.
        if result.http_status is None or not 200 <= result.http_status < 300 or not result.response:
            raise PortAuthError(result.message or result.error or "PortAuth evaluation failed")
        return result.response


def propose_substitution(
    order: dict[str, Any],
    substitute: str,
    proposed_price: float,
    credential: str,
    client: PortAuthClient,
) -> SubstitutionResult:
    """Ask PortAuth, then update a copy of the order only on explicit allow."""
    unchanged_order = copy.deepcopy(order)
    request_context = {
        "action": ACTION,
        "resource": f"/purchase-orders/{order['id']}",
        "proposedPrice": proposed_price,
    }

    try:
        evaluation = client.evaluate(credential, PRESENTER_ID, request_context)
    except PortAuthError as exc:
        return SubstitutionResult(False, unchanged_order, str(exc))

    if evaluation["decision"] != "allow":
        reason = evaluation.get("message") or evaluation.get("error") or "denied"
        return SubstitutionResult(False, unchanged_order, f"PortAuth denied the action: {reason}")

    updated_order = copy.deepcopy(order)
    updated_order["item"] = {
        "description": substitute,
        "unitPrice": proposed_price,
    }
    audit_id = evaluation.get("auditRecordId", "not returned")
    return SubstitutionResult(
        True,
        updated_order,
        f"PortAuth allowed the action (audit record: {audit_id})",
    )


def _positive_price(value: str) -> float:
    try:
        price = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("price must be a number") from exc
    if not 0 <= price < float("inf"):
        raise argparse.ArgumentTypeError("price must be a finite non-negative number")
    return price


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Propose a substitution for the built-in sample purchase order."
    )
    parser.add_argument("substitute", help="description of the proposed substitute")
    parser.add_argument("price", type=_positive_price, help="proposed unit price")
    parser.add_argument(
        "--credential-file",
        type=Path,
        default=DEFAULT_CREDENTIAL_FILE,
        help=f"signed credential file (default: {DEFAULT_CREDENTIAL_FILE})",
    )
    parser.add_argument(
        "--engine-url",
        default=os.environ.get("PORTAUTH_ENGINE_URL", DEFAULT_ENGINE_URL),
        help="PortAuth engine base URL",
    )
    parser.add_argument("--timeout", type=float, default=5.0, help="HTTP timeout in seconds")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        credential = args.credential_file.read_text(encoding="utf-8").strip()
    except OSError as exc:
        print(f"ERROR: cannot read credential file: {exc}", file=sys.stderr)
        return 2
    if not credential:
        print("ERROR: credential file is empty", file=sys.stderr)
        return 2

    print("Original order:")
    print(json.dumps(SAMPLE_ORDER, indent=2))
    result = propose_substitution(
        SAMPLE_ORDER,
        args.substitute,
        args.price,
        credential,
        PortAuthClient(args.engine_url, args.timeout),
    )
    print(f"\n{'APPROVED' if result.allowed else 'BLOCKED'}: {result.explanation}")
    print("Resulting order:")
    print(json.dumps(result.order, indent=2))
    return 0 if result.allowed else 1


if __name__ == "__main__":
    raise SystemExit(main())
