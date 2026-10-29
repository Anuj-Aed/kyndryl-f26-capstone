"""Issue the buyer root credential and confirm the buyer verifier accepts it."""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib import error, request

from agents.procurement_demo import PortAuthClient, PortAuthError
from portauth_chain.profiles import AGENTS, DEMO_CONTEXT, AuthorizationContext, request_context, root_claims
from portauth_chain.po_context import number

DEFAULT_ISSUER_URL = "http://localhost:3100"
DEFAULT_ENGINE_URL = "http://localhost:3200"
DEFAULT_ISSUER_KEY = "dev-issuer-key-change-me"
DEFAULT_OUT = Path(".portauth/root.jwt")
# A 4.9 % substitute on the demo line: 10 units at $1,049.
PERMIT_AMOUNT = 10490.0


def _iso(timestamp: int) -> str:
    return datetime.fromtimestamp(timestamp, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def issue_request(claims: dict[str, Any]) -> dict[str, Any]:
    """Translate root claims into the body PortAuth's `/credentials/issue` accepts.

    `validFrom` is left out so the issuer stamps `nbf` from its own clock.
    """
    return {
        "agentId": claims["sub"],
        "audience": claims["aud"],
        "permissions": claims["permissions"],
        "constraints": claims["constraints"],
        "validUntil": _iso(claims["exp"]),
    }


def issue_root(
    ctx: AuthorizationContext,
    now: datetime,
    issuer_url: str,
    issuer_key: str,
    opener: Callable[..., Any] = request.urlopen,
    timeout: float = 5.0,
    *, audiences: list[str] | None = None,
) -> dict[str, Any]:
    claims = root_claims(ctx, now)
    if audiences is not None:
        if (not isinstance(audiences, list) or not audiences or any(not isinstance(a, str) or not a.strip() for a in audiences)
                or len(set(audiences)) != len(audiences)):
            raise ValueError("audiences must be distinct nonempty strings")
        claims["aud"] = list(audiences)
    http_request = request.Request(
        f"{issuer_url.rstrip('/')}/credentials/issue",
        data=json.dumps(issue_request(claims)).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {issuer_key}"},
        method="POST",
    )
    try:
        with opener(http_request, timeout=timeout) as response:
            return json.loads(response.read())
    except error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace") or "no response body"
        raise PortAuthError(f"PortAuth issuer refused the root (HTTP {exc.code}): {detail}") from exc
    except (error.URLError, TimeoutError, OSError) as exc:
        raise PortAuthError(f"PortAuth issuer is unreachable: {getattr(exc, 'reason', exc)}") from exc
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise PortAuthError("PortAuth issuer returned invalid JSON") from exc


def root_permit_context(ctx: AuthorizationContext, amount: float = PERMIT_AMOUNT, vendor_ref: str = "V-VENDOR") -> dict[str, Any]:
    return request_context(ctx, "purchase_order:write_line", vendorRef=vendor_ref, amount=amount)


def scenario_context(path: Path) -> tuple[AuthorizationContext, float, str]:
    """Read the actual Odoo record identifiers exported by the setup command."""
    data = json.loads(path.read_text(encoding="utf-8"))
    binding = data["authorizationContext"]
    if (any(not isinstance(binding[key], str) or not binding[key].strip() for key in ("poId", "lineId"))
            or binding["currency"] != "USD" or data["vendorRef"] != "V-VENDOR"):
        raise ValueError("scenario must use the buyer profile's USD currency and approved vendor")
    return (AuthorizationContext(binding["poId"], binding["lineId"],
                                 number(binding["originalPrice"], positive=True), binding["currency"]),
            number(data["amount"]), data["vendorRef"])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--context-file", type=Path, help="Odoo scenario JSON from setup_guard_demo.sh")
    args = parser.parse_args(argv)

    issuer_url = os.environ.get("PORTAUTH_ISSUER_URL", DEFAULT_ISSUER_URL)
    issuer_key = os.environ.get("PORTAUTH_ISSUER_KEY", DEFAULT_ISSUER_KEY)
    engine_url = os.environ.get("PORTAUTH_ENGINE_URL", DEFAULT_ENGINE_URL)

    try:
        ctx, amount, vendor_ref = scenario_context(args.context_file) if args.context_file else (DEMO_CONTEXT, PERMIT_AMOUNT, "V-VENDOR")
    except (OSError, ValueError, KeyError, TypeError):
        print("ERROR: invalid Odoo scenario context file", file=sys.stderr)
        return 1
    try:
        issued = issue_root(ctx, datetime.now(timezone.utc), issuer_url, issuer_key)
    except PortAuthError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    credential = issued["credential"]
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(credential + "\n", encoding="utf-8")
    args.out.chmod(0o600)
    print(f"Issued root {issued.get('credentialId')} valid until {issued.get('validUntil')}; saved to {args.out}")

    try:
        result = PortAuthClient(engine_url).evaluate(
            credential, AGENTS["coordinator"], root_permit_context(ctx, amount, vendor_ref)
        )
    except PortAuthError as exc:
        print(f"REJECTED: {exc}", file=sys.stderr)
        return 1

    if result["decision"] != "allow":
        reason = result.get("message") or result.get("error") or "denied"
        print(f"DENIED: {result.get('error', '')} {reason}".strip(), file=sys.stderr)
        return 1
    print(f"ACCEPTED by the buyer verifier (audit record: {result.get('auditRecordId', 'not returned')})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
