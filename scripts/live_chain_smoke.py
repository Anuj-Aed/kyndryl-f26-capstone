"""Verify the live PortAuth engine accepts one four-link chain and rejects the engine-enforced WBS deny fixtures."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from portauth_chain.authorization import authorize
from portauth_chain.fixtures import DENY_FIXTURES, INGRESS_ENFORCED, build_valid_chain, payment_context
from portauth_chain.keys import KEY_NAMES, KeyConfigError, load_private_jwk
from portauth_chain.profiles import AGENTS, AuthorizationContext
from portauth_chain.tokens import decode_unverified
from portauth_chain.registration import register_fixture_prefixes
from portauth_chain.profiles import root_claims
from simulation.clients import http_json

ROOT = Path(__file__).resolve().parents[1]
FAST_DENY = "expired"
FAST_BUDGET_SECONDS = 30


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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT / ".portauth" / "odoo-root.jwt")
    parser.add_argument("--scenario", type=Path, default=ROOT / ".portauth" / "odoo-scenario.json")
    parser.add_argument("--engine-url", default=os.environ.get("PORTAUTH_ENGINE_URL", "http://127.0.0.1:3200"))
    parser.add_argument(
        "--fast",
        action="store_true",
        help=f"W1.5: send one permit and the {FAST_DENY!r} deny fixture, within {FAST_BUDGET_SECONDS} s",
    )
    args = parser.parse_args(argv)
    started = time.monotonic()

    try:
        ctx = _context(args.scenario)
        root = args.root.read_text(encoding="utf-8").strip()
        if not root:
            raise ValueError("live root credential is empty")
        root_payload = decode_unverified(root)
        if root_payload.get("sub") != AGENTS["coordinator"]:
            raise RuntimeError("live root subject is not the coordinator")
        signers = {name: load_private_jwk(name) for name in KEY_NAMES}
        now = datetime.now(timezone.utc)
        valid_chain = build_valid_chain(signers, ctx, now, root_token=root)
        register_fixture_prefixes(valid_chain)
        allowed = _evaluate(args.engine_url, ctx, valid_chain)
        if not allowed.allowed or not allowed.decision_id:
            raise RuntimeError(f"four-link chain was not permitted ({allowed.error or 'no decision'})")
        print(f"PASS: live four-link allow; audit={allowed.decision_id}")

        if args.fast:
            selected = [fixture for fixture in DENY_FIXTURES if fixture.name == FAST_DENY]
            if len(selected) != 1:
                raise RuntimeError(f"W1.5 needs exactly one deny fixture named {FAST_DENY!r}; found {len(selected)}")
        else:
            selected = [fixture for fixture in DENY_FIXTURES if fixture.name not in INGRESS_ENFORCED]
            for fixture in DENY_FIXTURES:
                if fixture.name in INGRESS_ENFORCED:
                    print(
                        f"DELEGATED: {fixture.name}: enforced at Odoo ingress; "
                        "covered by simulation.tests.live_deny_suite"
                    )

        for fixture in selected:
            fixture_root = root
            if fixture.name in {"wrong_audience", "wrong_vendor"}:
                from portauth_chain.issue_root import issue_request
                claims = root_claims(ctx, now)
                if fixture.name == "wrong_audience":
                    claims["aud"] = "urn:portauth:receiver:unknown"
                else:
                    vendor = next(c for c in claims["constraints"] if c.get("field") == "vendorRef")
                    vendor["allowed"] = ["V-OTHER"]
                status, issued = http_json(os.environ.get("PORTAUTH_ISSUER_URL", "http://127.0.0.1:3100") + "/credentials/issue",
                    issue_request(claims), {"Authorization": "Bearer " + os.environ.get("PORTAUTH_ISSUER_KEY", "dev-issuer-key-change-me")})
                if status != 201:
                    raise RuntimeError(f"{fixture.name.replace('_', '-').title()} issuer fixture could not be created")
                fixture_root = issued["credential"]
            chain = fixture.build(signers, ctx, now, fixture_root)
            register_fixture_prefixes(chain)
            denied = _evaluate(args.engine_url, ctx, chain)
            if denied.allowed or denied.error != fixture.expected_error or not denied.decision_id:
                reason = denied.error or ("unexpected permit" if denied.allowed else "missing denial reason")
                raise RuntimeError(
                    f"live deny fixture {fixture.name!r} expected {fixture.expected_error!r}, got {reason!r}"
                )
            print(f"PASS: live deny {fixture.name}; reason={denied.error}; audit={denied.decision_id}")

        if args.fast:
            elapsed = time.monotonic() - started
            if elapsed > FAST_BUDGET_SECONDS:
                raise RuntimeError(
                    f"W1.5 live verifier smoke took {elapsed:.2f}s, over the {FAST_BUDGET_SECONDS} s budget"
                )
    except (KeyConfigError, OSError, ValueError, RuntimeError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1

    if args.fast:
        print(f"PASS: W1.5 live verifier smoke (1 permit, 1 deny) in {elapsed:.2f}s")
    else:
        print(
            f"PASS: live engine accepted the valid chain and rejected all {len(selected)} "
            "engine-enforced WBS deny fixtures."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
