"""Verify the live PortAuth engine accepts one four-link chain and all WBS deny fixtures."""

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
from portauth_chain.profiles import AGENTS, AuthorizationContext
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
            chain = fixture.build(signers, ctx, now, root)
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

    print(f"PASS: live engine accepted the valid chain and rejected all {len(DENY_FIXTURES)} WBS deny fixtures.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
