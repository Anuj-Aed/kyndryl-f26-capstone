"""Real guarded JSON-2 writes. Run setup_guard_demo.sh first and source keys.env.

Uses only the configured development scenario. It changes the seeded RFQ line.
--exercise-outage briefly stops the Compose engine and always restarts it.
"""

import argparse
import copy
import json
import os
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from portauth_chain.header import encode_chain
from portauth_chain.issue_root import issue_request
from portauth_chain.keys import load_private_jwk
from portauth_chain.profiles import AGENTS, AuthorizationContext, d1_claims, root_claims
from portauth_chain.registration import register_chain
from uuid import uuid4
from portauth_chain.tokens import decode_unverified, sign


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", type=Path, default=Path(".portauth/odoo-scenario.json"))
    parser.add_argument("--root", type=Path, default=Path(".portauth/odoo-root.jwt"))
    parser.add_argument("--exercise-outage", action="store_true")
    args = parser.parse_args(argv)
    scenario = json.loads(args.scenario.read_text())
    odoo = os.environ.get("PORTAUTH_ODOO_URL", "http://127.0.0.1:8069").rstrip("/")
    issuer = os.environ.get("PORTAUTH_ISSUER_URL", "http://127.0.0.1:3100").rstrip("/")
    engine = os.environ.get("PORTAUTH_ENGINE_URL", "http://127.0.0.1:3200").rstrip("/")
    binding = scenario["authorizationContext"]
    ctx = AuthorizationContext(binding["poId"], binding["lineId"], binding["originalPrice"], binding["currency"])
    line_id = int(ctx.line_id)
    root = args.root.read_text().strip()
    key = load_private_jwk("coordinator")
    now = datetime.now(timezone.utc)
    # The price-only checks start on the seeded original product. Bind their
    # credential to that product; the substitution below uses a separate child
    # credential bound to the selected substitute.
    child = d1_claims(decode_unverified(root), now, product_id=scenario["originalProductId"])
    chain = [root, sign(child, key)]
    register_chain(chain)

    def rpc(method, body, credentials=None, attempt="guard-smoke"):
        headers = {"Content-Type": "application/json", "Authorization": "Bearer " + scenario["apiKey"],
                   "X-Odoo-Database": scenario["database"]}
        if credentials is not None:
            headers.update({"X-PortAuth-Chain": encode_chain(credentials), "Idempotency-Key": attempt})
        req = Request(f"{odoo}/json/2/purchase.order.line/{method}", data=json.dumps(body).encode(), headers=headers)
        try:
            with urlopen(req, timeout=10) as response:
                return response.status, json.load(response)
        except HTTPError as exc:
            return exc.code, json.load(exc)

    def price():
        status, rows = rpc("read", {"ids": [line_id], "fields": ["price_unit"]})
        assert status == 200 and len(rows) == 1, "Cannot read the scenario line"
        return rows[0]["price_unit"]

    def write(proposed, credentials, label, expected=200, reason=None):
        previous = price()
        status, response = rpc("write", {"ids": [line_id], "vals": {"price_unit": proposed}}, credentials, label)
        assert status == expected, f"{label}: expected HTTP {expected}, got {status}"
        if expected == 200:
            assert price() == proposed, f"{label}: allowed price was not persisted"
        else:
            assert response.get("name") == "odoo.exceptions.AccessError", label
            message = response.get("message", "")
            assert "decision_id=" in message, f"{label}: missing decision ID/unavailable marker"
            assert reason is None or reason in message, f"{label}: unexpected rejection reason: {message}"
            assert price() == previous, f"{label}: denied request changed the line"
        print("PASS:", label)

    original = ctx.original_price
    write(round(original * 1.049, 2), chain, "4.9-percent-allow")
    write(round(original * 1.078, 2), chain, "7.8-percent-deny", 403, "priceIncreasePct")
    write(original * 1.02, chain, "first-two-percent")
    write(round(original * 1.02 ** 2, 4), chain, "second-two-percent")
    write(round(original * 1.02 ** 3, 4), chain, "third-two-percent-deny", 403, "priceIncreasePct")

    def issue_variant(mutate):
        claims = root_claims(ctx, now)
        mutate(claims)
        body = json.dumps(issue_request(claims)).encode()
        req = Request(issuer + "/credentials/issue", data=body, headers={"Content-Type": "application/json",
            "Authorization": "Bearer " + os.environ.get("PORTAUTH_ISSUER_KEY", "dev-issuer-key-change-me")})
        with urlopen(req, timeout=5) as response:
            token = json.load(response)["credential"]
        variant = [token, sign(d1_claims(decode_unverified(token), now,
                                       product_id=scenario["originalProductId"]), key)]
        register_chain(variant)
        return variant

    for field, value in (("authorizationContext.poId", "PO-OTHER"),
                         ("authorizationContext.lineId", "999999999")):
        def mutate(claims, field=field, value=value):
            next(c for c in claims["constraints"] if c.get("field") == field)["pattern"] = value
        write(original, issue_variant(mutate), "wrong-" + field, 403, field)

    def wrong_vendor(claims):
        claims["constraints"][0]["allowed"] = ["V-OTHER"]

    write(original, issue_variant(wrong_vendor), "wrong-vendor", 403, "vendorRef")

    def low_amount(claims):
        next(c for c in claims["constraints"] if c.get("field") == "amount")["value"] = 1

    write(original, issue_variant(low_amount), "projected-total-over-cap", 403, "constraint=amount")

    def wrong_currency(claims):
        next(c for c in claims["constraints"] if c.get("field") == "authorizationContext.currency")["allowed"] = ["EUR"]
        next(c for c in claims["constraints"] if c.get("field") == "authorizationContext.originalPrice")["currency"] = "EUR"

    write(original, issue_variant(wrong_currency), "wrong-currency", 403, "authorizationContext.currency")
    wrong_subject = copy.deepcopy(child)
    wrong_subject.update(sub=AGENTS["ap"], jti="urn:uuid:" + str(uuid4()))
    subject_chain = [root, sign(wrong_subject, key)]
    register_chain(subject_chain)
    write(original, subject_chain, "wrong-presenter", 403, "subject_binding")
    expired = copy.deepcopy(child)
    expired.update(iat=int(now.timestamp()) - 120, nbf=int(now.timestamp()) - 120, exp=int(now.timestamp()) - 60)
    write(original, [root, sign(expired, key)], "expired-child", 403, "credential_expired")
    token = chain[-1]
    parts = token.split(".")
    parts[-1] = ("A" if parts[-1][0] != "A" else "B") + parts[-1][1:]
    write(original, [root, ".".join(parts)], "tampered-signature", 403, "signature_invalid")

    # Exercise an actual product substitution, including the product's stored attributes.
    substitute_chain = [root, sign(d1_claims(decode_unverified(root), now,
                                             product_id=scenario["substituteProductId"]), key)]
    register_chain(substitute_chain)
    status, _ = rpc("write", {"ids": [line_id], "vals": {
        "product_id": scenario["substituteProductId"], "price_unit": original}},
        substitute_chain, "product-substitution")
    assert status == 200, "Live product substitution failed"
    status, records = rpc("read", {"ids": [line_id], "fields": ["product_id"]})
    assert status == 200 and records[0]["product_id"][0] == scenario["substituteProductId"]
    print("PASS: real product substitution")

    if args.exercise_outage:
        subprocess.run(["docker", "compose", "stop", "portauth-engine"], check=True)
        try:
            write(original, substitute_chain, "verifier-outage", 403, "verifier_unavailable")
        finally:
            subprocess.run(["docker", "compose", "up", "-d", "--no-build", "portauth-engine"], check=True)
        for _ in range(30):
            try:
                with urlopen(engine + "/health", timeout=1):
                    break
            except OSError:
                time.sleep(0.5)
        write(original, substitute_chain, "verifier-recovered")
    status, _ = rpc("write", {"ids": [line_id], "vals": {
        "product_id": scenario.get("originalProductId", scenario["substituteProductId"]), "price_unit": original}},
        chain, "restore-scenario")
    assert status == 200, "Could not restore the initial product and price"
    print("PASS: restored scenario product and price")


if __name__ == "__main__":
    main()
