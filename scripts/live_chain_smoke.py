"""Verify a live four-link chain, engine denials, and Odoo oversized-header ingress."""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from portauth_chain.authorization import authorize
from portauth_chain.fixtures import DENY_FIXTURES, build_valid_chain, payment_context
from portauth_chain.keys import KEY_NAMES, KeyConfigError, load_private_jwk
from portauth_chain.profiles import AGENTS, AuthorizationContext, root_claims
from portauth_chain.issue_root import issue_request
from simulation.clients import http_json
from portauth_chain.header import encode_chain
from portauth_chain.tokens import decode_unverified

ROOT = Path(__file__).resolve().parents[1]


def _context(path: Path) -> AuthorizationContext:
    try:
        scenario = json.loads(path.read_text(encoding="utf-8"))
        raw = scenario["authorizationContext"]
        return AuthorizationContext(
            po_id=raw["poId"],
            line_id=str(raw["lineId"]),
            original_price=float(raw["originalPrice"]),
            currency=raw["currency"],
        )
    except (OSError, ValueError, KeyError, TypeError):
        raise ValueError(f"cannot read a valid authorization context from {path}") from None


def _evaluate(engine_url: str, ctx: AuthorizationContext, chain: list[str]):
    context = payment_context(ctx)
    return authorize(
        credentials=chain,
        presenter_id=AGENTS["payments"],
        operation=context.pop("action"),
        resource=context.pop("resource"),
        context=context,
        engine_url=engine_url,
        timeout=10,
    )


def _wrong_audience_root(ctx, now):
    # Obtain a genuinely issuer-signed/stored credential. Re-signing the live
    # root with the offline fixture key tests signature failure, not audience.
    claims = root_claims(ctx, now)
    claims["aud"] = "urn:portauth:receiver:unknown"
    status, result = http_json(
        os.environ.get("PORTAUTH_ISSUER_URL", "http://localhost:3100").rstrip("/") + "/credentials/issue",
        issue_request(claims), {"Authorization": "Bearer " + os.environ.get("PORTAUTH_ISSUER_KEY", "dev-issuer-key-change-me")},
        timeout=10)
    if status != 201 or not isinstance(result, dict) or not isinstance(result.get("credential"), str):
        raise RuntimeError("issuer could not create the isolated wrong-audience root")
    return result["credential"]


def _check_oversized_ingress(ctx, chain, scenario_path):
    # The 32 KiB chain-header bound belongs to JSON-2 ingress, not /evaluate/batch.
    # Use a harmless write, real role key and the exact encoded oversized header.
    scenario = json.loads(scenario_path.read_text(encoding="utf-8"))
    status, body = http_json(
        os.environ.get("PORTAUTH_ODOO_URL", "http://localhost:8069").rstrip("/")
        + "/json/2/purchase.order.line/write",
        {"ids": [int(ctx.line_id)], "vals": {"price_unit": ctx.original_price}},
        {"Authorization": "Bearer " + scenario["apiKey"],
         "X-Odoo-Database": scenario["database"], "X-PortAuth-Chain": encode_chain(chain),
         "Idempotency-Key": "live-fixture-oversized"}, timeout=10)
    if status != 403 or not isinstance(body, dict) or "X-PortAuth-Chain exceeds 32768 bytes" not in str(body.get("message", "")):
        raise RuntimeError("oversized chain was not rejected by Odoo ingress")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT / ".portauth" / "odoo-root.jwt")
    parser.add_argument("--scenario", type=Path, default=ROOT / ".portauth" / "odoo-scenario.json")
    parser.add_argument("--engine-url", default=os.environ.get("PORTAUTH_ENGINE_URL", "http://localhost:3200"))
    args = parser.parse_args(argv)

    try:
        ctx = _context(args.scenario)
        root = args.root.read_text(encoding="utf-8").strip()
        if not root:
            raise ValueError("live root credential is empty")
        root_claims = decode_unverified(root)
        if root_claims.get("sub") != AGENTS["coordinator"]:
            raise RuntimeError("live root subject is not the coordinator")
        signers = {name: load_private_jwk(name) for name in KEY_NAMES}
        now = datetime.now(timezone.utc)
        valid_chain = build_valid_chain(signers, ctx, now, root_token=root)
        allowed = _evaluate(args.engine_url, ctx, valid_chain)
        if not allowed.allowed or not allowed.decision_id:
            raise RuntimeError(f"four-link chain was not permitted ({allowed.error or 'no decision'})")
        print(f"PASS: live four-link allow; audit={allowed.decision_id}")

        for fixture in DENY_FIXTURES:
            fixture_root = _wrong_audience_root(ctx, now) if fixture.name == "wrong_audience" else root
            chain = fixture.build(signers, ctx, now, fixture_root)
            if fixture.name == "oversized":
                _check_oversized_ingress(ctx, chain, args.scenario)
                print("PASS: live deny oversized; reason=chain_too_large; boundary=Odoo ingress")
                continue
            denied = _evaluate(args.engine_url, ctx, chain)
            if denied.allowed or denied.error != fixture.expected_error or not denied.decision_id:
                reason = denied.error or ("unexpected permit" if denied.allowed else "missing denial reason")
                raise RuntimeError(
                    f"live deny fixture {fixture.name!r} expected {fixture.expected_error!r}, got {reason!r}"
                )
            print(f"PASS: live deny {fixture.name}; reason={denied.error}; audit={denied.decision_id}")
    except (KeyConfigError, OSError, ValueError, RuntimeError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1

    print(f"PASS: live stack accepted the valid chain and rejected all {len(DENY_FIXTURES)} WBS deny fixtures.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
