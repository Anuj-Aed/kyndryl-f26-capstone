"""Explicit real-PortAuth W9 smoke check; not an offline unit test.

Uses the existing issuer API unchanged to issue fresh SINGLE-audience test
credentials. Never claims multi-audience/delegated-chain acceptance.
"""
import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import tempfile
import threading
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen
from uuid import uuid4

import jwt
from brenner.integration import snapshot
from brenner.receiver import Receiver
from brenner.server import make_server
from brenner.setup import public_snapshot
from brenner.state import SupplierAdmin
from portauth_chain.header import encode_chain
from portauth_chain.keys import generate_private_jwk, public_jwk
from portauth_chain.profiles import AGENTS, BUYER_ISSUER_ID, OPERATIONS, AuthorizationContext, d1_claims, root_claims
from portauth_chain.tokens import decode_unverified, sign


def http(url, body=None, headers=None, method=None):
    req = Request(url, data=json.dumps(body).encode() if body is not None else None,
                  headers={"Content-Type": "application/json", **(headers or {})}, method=method)
    try:
        response = urlopen(req, timeout=10)
    except HTTPError as exc:
        response = exc
    with response:
        return response.status, None if response.status == 204 else json.load(response)


def configure_root(engine, engine_auth, row, existing):
    target = engine + "/admin/issuers/" + quote(BUYER_ISSUER_ID, safe="")
    if any(r["issuer_id"] == BUYER_ISSUER_ID for r in existing):
        status, _ = http(target, None, engine_auth, "DELETE")
        if status != 204:
            raise RuntimeError("Could not clear old Brenner root overrides")
    status, _ = http(engine + "/admin/issuers", row, engine_auth, "POST")
    if status != 201:
        raise RuntimeError("Could not configure Brenner's strict root trust")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--configure-root-from-issuer", action="store_true", required=True,
                        help="explicitly pin current local Caldwell issuer key in Brenner's registry")
    parser.add_argument("--output", type=Path, default=Path(".portauth/brenner/live-results.json"))
    parser.add_argument("--deployed", action="store_true", help="exercise the running Docker receiver on localhost:3300")
    args = parser.parse_args(argv)
    issuer, engine = "http://localhost:3100", "http://127.0.0.1:3400"
    issuer_auth = {"Authorization": "Bearer " + os.environ.get("PORTAUTH_ISSUER_KEY", "dev-issuer-key-change-me")}
    engine_auth = {"Authorization": "Bearer " + os.environ.get("BRENNER_ENGINE_ADMIN_KEY", "brenner-admin-dev-only")}
    audience = "http://brenner-engine:3200"
    now = datetime.now(timezone.utc)
    ctx = AuthorizationContext("W9-" + uuid4().hex[:12], "1", 50.0, "USD")
    profile = d1_claims(root_claims(ctx, now), now)

    def issue(*, role="procurement", aud=audience, expired=False, permissions=None):
        body = dict(agentId=AGENTS[role], audience=aud, permissions=permissions or list(OPERATIONS),
                    constraints=profile["constraints"], validUntil=(now + timedelta(minutes=20)).isoformat())
        if expired:
            body.update(validFrom=(now - timedelta(minutes=10)).isoformat(), validUntil=(now - timedelta(minutes=1)).isoformat())
        status, data = http(issuer + "/credentials/issue", body, issuer_auth)
        if status != 201:
            raise RuntimeError("Existing issuer could not issue test credential")
        return data

    valid = issue()
    kid = jwt.get_unverified_header(valid["credential"])["kid"]
    status, jwks = http(issuer + "/.well-known/jwks.json")
    approved = public_snapshot({"keys": [k for k in jwks["keys"] if k.get("kid") == kid]})
    public_dir = Path(".portauth/brenner/jwks")
    public_dir.mkdir(parents=True, exist_ok=True)
    (public_dir / "buyer_issuer.json").write_text(json.dumps(approved), encoding="utf-8")
    row = dict(issuerId=BUYER_ISSUER_ID, trustTier=1, trustedForPermissions=list(OPERATIONS),
               jwksUri="http://brenner-jwks:8080/buyer_issuer.json", label="Explicitly approved local Caldwell issuer")
    status, existing = http(engine + "/admin/issuers", headers=engine_auth)
    allowed_ids = {BUYER_ISSUER_ID, AGENTS["coordinator"], AGENTS["procurement"], AGENTS["ap"]}
    if status != 200 or any(r["issuer_id"] not in allowed_ids for r in existing.get("issuers", [])):
        raise RuntimeError("Brenner registry contains unapproved issuers; inspect before live tests")
    configure_root(engine, engine_auth, row, existing["issuers"])

    results = []
    with tempfile.TemporaryDirectory() as temp:
        path = Path(".portauth/brenner/state/supplier.db") if args.deployed else Path(temp) / "live.db"
        admin = SupplierAdmin(path)
        server = None
        if args.deployed:
            base = "http://127.0.0.1:3300"
        else:
            receiver = Receiver(path, engine_url=engine, root_kid=kid)
            server = make_server(receiver, port=0)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{server.server_port}"
        def seed(name):
            admin.seed(dict(namespace=name, po_ref=ctx.po_id, line_id="1", offer_id="Q-049", original_price="50.00",
                            unit_price="52.45", quantity=100, currency="USD", vendor_ref="V-VENDOR", customer_ref="C-CALDWELL"))
            return dict(namespace=name, po_ref=ctx.po_id, line_id="1", offer_id="Q-049")
        normal_body = seed("live-" + uuid4().hex[:12])
        def submit(name, token, expected, reason=None, *, route="/order/accept", body=None):
            body = body or normal_body
            before = snapshot(path, {"namespace": body["namespace"]})
            status, response = http(base + route, body, {"X-PortAuth-Chain": encode_chain([token]), "Idempotency-Key": name})
            if status != expected or (reason and response.get("constraint") != reason):
                raise AssertionError((name, status, response.get("constraint")))
            state = snapshot(path, {"namespace": body["namespace"]})
            if expected != 200 and state != before:
                raise AssertionError("Denied request changed supplier state")
            results.append(dict(case=name, http_status=status, **response, state=state))
        try:
            submit("valid", valid["credential"], 200)
            submit("expired", issue(expired=True)["credential"], 403, "credential_expired")
            parts = valid["credential"].split(".")
            payload = decode_unverified(valid["credential"])
            payload["permissions"] = ["vendor_remittance:send"]
            import base64
            parts[1] = base64.urlsafe_b64encode(json.dumps(payload).encode()).rstrip(b"=").decode()
            submit("tampered_payload", ".".join(parts), 403, "signature_invalid")
            submit("wrong_audience", issue(aud="http://portauth-engine:3200")["credential"], 403, "audience_mismatch")
            submit("wrong_presenter", issue(role="payments")["credential"], 403, "subject_binding_mismatch")
            submit("insufficient_permission", issue(permissions=["vendor_bill:post"])["credential"], 403, "permission_denied")
            revoked = issue()
            status, _ = http(issuer + "/credentials/revoke", {"credentialId": revoked["credentialId"]}, issuer_auth)
            if status != 200:
                raise AssertionError("Could not revoke the isolated test credential")
            submit("revoked", revoked["credential"], 403, "credential_revoked")

            # A genuinely reachable second JWKS endpoint: the root allowlist
            # rejects before discovery, so it cannot become a trusted authority.
            from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
            other_key = generate_private_jwk("second-issuer")
            class PublicKeys(BaseHTTPRequestHandler):
                def do_GET(self):
                    data = json.dumps({"keys": [public_jwk(other_key)]}).encode()
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(data)
                def log_message(self, *_):
                    pass
            unknown = ThreadingHTTPServer(("127.0.0.1", 0), PublicKeys)
            t = threading.Thread(target=unknown.serve_forever, daemon=True)
            t.start()
            try:
                unknown_url = f"http://127.0.0.1:{unknown.server_port}"
                if http(unknown_url + "/.well-known/jwks.json")[0] != 200:
                    raise AssertionError("Second issuer's public key is not reachable")
                payload = decode_unverified(valid["credential"])
                payload["iss"] = unknown_url
                submit("unknown_issuer_reachable_jwks", sign(payload, other_key), 403, "untrusted_issuer")
            finally:
                unknown.shutdown()
                t.join()
                unknown.server_close()

            # Remittance uses a separately issued payments credential; this is
            # endpoint coverage, NOT the blocked identical delegated-chain proof.
            admin.record_payment(normal_body["namespace"], "PAY-live", "BILL-live", "5245.00", "USD", "BNK1")
            submit("remittance_valid", issue(role="payments")["credential"], 200, route="/remittance",
                   body={**normal_body, "payment_ref": "PAY-live", "bill_ref": "BILL-live"})
        finally:
            if server:
                server.shutdown()
                thread.join()
                server.server_close()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(dict(scope=("Docker receiver" if args.deployed else "Temporary receiver HTTP") +
                                         " + real isolated PortAuth; single audience only",
                                         timestamp=datetime.now(timezone.utc).isoformat(), results=results), indent=2) + "\n", encoding="utf-8")
    print(f"PASS: {len(results)} real-PortAuth cases; report: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
