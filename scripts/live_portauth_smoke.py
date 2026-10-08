#!/usr/bin/env python3
"""Exercise the live CLI and prove the deny response itself uses HTTP 200."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from urllib import request


ROOT = Path(__file__).resolve().parent.parent
CREDENTIAL_PATH = Path(
    os.environ.get("PORTAUTH_CREDENTIAL_FILE", ".portauth/demo-credential.jwt")
)
if not CREDENTIAL_PATH.is_absolute():
    CREDENTIAL_PATH = ROOT / CREDENTIAL_PATH
ENGINE_URL = f"{os.environ.get('PORTAUTH_ENGINE_URL', 'http://localhost:3200').rstrip('/')}/evaluate"


def run_cli(description: str, price: int, expected_exit: int) -> dict:
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "agents.procurement_demo",
            description,
            str(price),
            "--credential-file",
            str(CREDENTIAL_PATH),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != expected_exit:
        raise AssertionError(
            f"{price} CLI exit code was {completed.returncode}, expected {expected_exit}\n"
            f"stdout:\n{completed.stdout}\nstderr:\n{completed.stderr}"
        )
    marker = "Resulting order:\n"
    if marker not in completed.stdout:
        raise AssertionError(f"CLI did not print a resulting order:\n{completed.stdout}")
    return json.loads(completed.stdout.split(marker, 1)[1])


credential = CREDENTIAL_PATH.read_text(encoding="utf-8").strip()
allowed_order = run_cli("Ergonomic keyboard", 80, 0)
if allowed_order["item"] != {"description": "Ergonomic keyboard", "unitPrice": 80.0}:
    raise AssertionError(f"$80 substitution produced unexpected order: {allowed_order}")

denied_order = run_cli("Premium keyboard", 120, 1)
expected_original = {"description": "Standard keyboard", "unitPrice": 50.0}
if denied_order["item"] != expected_original:
    raise AssertionError(f"$120 denial changed the order: {denied_order}")

payload = json.dumps(
    {
        "credential": credential,
        "presenterId": "agent:procurement-demo-001",
        "requestContext": {
            "action": "purchase_order:substitute",
            "resource": "/purchase-orders/PO-1001",
            "proposedPrice": 120,
        },
    }
).encode("utf-8")
http_request = request.Request(
    ENGINE_URL,
    data=payload,
    headers={"Content-Type": "application/json"},
    method="POST",
)
with request.urlopen(http_request, timeout=5) as response:
    status = response.status
    evaluation = json.load(response)
if status != 200 or evaluation.get("decision") != "deny":
    raise AssertionError(
        f"expected HTTP 200 with deny for $120, got HTTP {status}: {evaluation}"
    )

print("PASS: live $80 allow (exit 0) updated the order.")
print("PASS: live $120 deny (exit 1, HTTP 200) left the order unchanged.")
