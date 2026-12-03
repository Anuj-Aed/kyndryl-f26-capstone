"""Role-owned internal service for prescribed credential delegation.

Each process is configured for exactly one delegating role and receives only
that role's private key.  The public simulation/runtime remains the workflow
facade; it asks the current credential owner to mint the next link instead of
loading every agent key itself.
"""

from __future__ import annotations

import argparse
import hmac
import json
import os
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from portauth_chain.delegator import Delegator
from portauth_chain.header import encode_chain
from portauth_chain.keys import load_private_jwk
from portauth_chain.profiles import AGENTS, d1_claims, d2_claims, d3_claims
from portauth_chain.tokens import decode_unverified, sign
from portauth_chain.wallet import Wallet
from simulation.clients import http_json


HANDOFFS = {
    "coordinator": ("procurement", d1_claims),
    "procurement": ("ap", d2_claims),
    "ap": ("payments", d3_claims),
}
ROLES = tuple(AGENTS)
ACTION_ROLES = {
    "amend": "procurement", "accept": "procurement", "post": "ap",
    "pay": "payments", "pay_repeat": "payments", "remit": "payments",
}


def expire_payment_fixture(role, chain, *, environ=None, now=None):
    """Re-sign an already-registered Payments leaf as expired, preserving its jti."""
    if role != "ap" or not isinstance(chain, list) or len(chain) < 2:
        raise ValueError("only AP can expire a Payments fixture")
    claims = decode_unverified(chain[-1])
    if claims.get("sub") != AGENTS["payments"] or claims.get("iss") != AGENTS["ap"]:
        raise ValueError("fixture leaf is not an AP-issued Payments credential")
    timestamp = int((datetime.now(timezone.utc) if now is None else now).timestamp())
    claims.update(iat=timestamp - 30, nbf=timestamp - 30, exp=timestamp - 1)
    result = list(chain)
    result[-1] = sign(claims, load_private_jwk("ap", os.environ if environ is None else environ))
    return result


def delegate_chain(role, chain, *, bill_id=None, product_id=None, expired_fixture=False, environ=None, now=None):
    """Mint the one child link prescribed for ``role`` using only its key."""
    if role not in HANDOFFS:
        raise ValueError("role does not delegate")
    if not isinstance(chain, list) or not chain or any(not isinstance(token, str) or not token for token in chain):
        raise ValueError("chain must contain compact credentials")
    if sum(len(token.encode("utf-8")) for token in chain) > 32768:
        raise ValueError("chain is too large")
    child_role, builder = HANDOFFS[role]
    wallet = Wallet(chain, role, load_private_jwk(role, os.environ if environ is None else environ))
    timestamp = datetime.now(timezone.utc) if now is None else now
    if expired_fixture:
        if role != "ap":
            raise ValueError("only AP can create the expired-payment fixture")
        timestamp -= timedelta(seconds=30)
    fields = {}
    if role == "coordinator":
        if product_id is None:
            raise ValueError("coordinator delegation requires product_id")
        fields["product_id"] = product_id
    elif role == "procurement":
        if not isinstance(bill_id, str):
            raise ValueError("procurement delegation requires bill_id")
        fields["bill_id"] = bill_id
    elif bill_id is not None:
        raise ValueError("bill_id is only accepted for procurement delegation")
    profile = builder(wallet.parent_claims, timestamp, **fields)
    if expired_fixture:
        profile["exp"] = int((timestamp + timedelta(seconds=29)).timestamp())
    Delegator(wallet).mint_child(
        AGENTS[child_role], profile["permissions"], profile["constraints"], timestamp, profile["exp"])
    return list(wallet.chain)


def _decode_leaf(chain):
    if not isinstance(chain, list) or not chain:
        raise ValueError("credential chain is missing")
    return decode_unverified(chain[-1]).get("sub")


class ActionExecutor:
    def __init__(self, role, *, odoo_url, odoo_database, odoo_key, brenner_url):
        self.role = role
        self.odoo_url = odoo_url
        self.odoo_database = odoo_database
        self.odoo_key = odoo_key
        self.brenner_url = brenner_url
        self.wizard_lock = threading.Lock()
        self.wizards = {}
        self.wizard_inputs = {}

    def rpc(self, model, method, body, chain, key):
        return http_json(
            f"{self.odoo_url}/json/2/{model}/{method}", body,
            {"Authorization": "Bearer " + self.odoo_key, "X-Odoo-Database": self.odoo_database,
             "X-PortAuth-Chain": encode_chain(chain), "Idempotency-Key": key},
        )

    def execute(self, body, *, preview=False):
        checkpoint = body.get("checkpoint")
        action = "pay" if checkpoint == "pay_repeat" else checkpoint
        expected_role = ACTION_ROLES.get(checkpoint)
        if preview and checkpoint == "amend" and self.role == "coordinator":
            expected_role = "coordinator"
        if expected_role != self.role:
            raise ValueError("action does not belong to this role")
        binding, proposal, chain, key = (body.get(name) for name in ("binding", "proposal", "chain", "key"))
        if (not isinstance(binding, dict) or not isinstance(proposal, dict)
                or not isinstance(chain, list) or not isinstance(key, str) or not key):
            raise ValueError("action request is malformed")
        if _decode_leaf(chain) != AGENTS[self.role]:
            raise ValueError("credential leaf does not belong to service role")
        if action == "amend":
            method = "check_offer" if preview else "write"
            payload = {"ids": [binding["line_id"]], "vals": {
                "product_id": binding["substitute_product_id"], "price_unit": float(proposal["unit_price"])}}
            return self.rpc("purchase.order.line", method, payload, chain, key)
        if action == "post":
            method = "check_portauth_post" if preview else "action_post"
            return self.rpc("account.move", method, {"ids": [binding["bill_id"]]}, chain, key)
        if action == "pay":
            return self._payment(binding, proposal, chain, key, preview=preview)
        if action in {"accept", "remit"}:
            return self._vendor(action, body, chain, key, preview=preview)
        raise ValueError("action is not available")

    def _payment(self, binding, proposal, chain, key, *, preview):
        journal_id = binding["journal_ids"][proposal["journal_code"]]
        inputs = (binding["bill_id"], journal_id, str(proposal["total"]), tuple(chain))
        with self.wizard_lock:
            if key in self.wizard_inputs and self.wizard_inputs[key] != inputs:
                raise ValueError("repeated payment changed protected inputs")
            wizard_id = self.wizards.get(key)
            if wizard_id is None:
                status, created = self.rpc("account.payment.register", "create", {
                    "vals_list": [{"journal_id": journal_id, "amount": float(proposal["total"])}],
                    "context": {"active_model": "account.move", "active_ids": [binding["bill_id"]],
                                "active_id": binding["bill_id"]}}, chain, key + ":wizard")
                if status != 200 or not isinstance(created, list) or len(created) != 1 or type(created[0]) is not int:
                    raise ValueError("payment wizard could not be created")
                wizard_id = created[0]
                self.wizards[key], self.wizard_inputs[key] = wizard_id, inputs
        method = "check_portauth_payment" if preview else "action_create_payments"
        return self.rpc("account.payment.register", method, {
            "ids": [wizard_id], "context": {"active_model": "account.move",
                                            "active_ids": [binding["bill_id"]]}}, chain, key)

    def _vendor(self, action, body, chain, key, *, preview):
        vendor_request = body.get("vendor_request")
        if not isinstance(vendor_request, dict):
            raise ValueError("vendor request is missing")
        path = "/order/check" if preview else "/order/accept" if action == "accept" else "/remittance"
        return http_json(self.brenner_url + path, vendor_request,
                         {"X-PortAuth-Chain": encode_chain(chain), "Idempotency-Key": key})


def _read_json(handler):
    if (len(handler.headers.get_all("Content-Length", [])) != 1
            or handler.headers.get("Transfer-Encoding")
            or handler.headers.get("Content-Type", "").split(";", 1)[0] != "application/json"):
        raise ValueError
    size = int(handler.headers["Content-Length"])
    if not 1 <= size <= 512_000:
        raise ValueError
    body = json.loads(handler.rfile.read(size))
    if not isinstance(body, dict):
        raise ValueError
    return body


def _dispatch(role, service_env, executor, path, body):
    if path == "/delegate":
        if set(body) - {"chain", "bill_id", "product_id", "expired_fixture"} or "chain" not in body:
            raise ValueError
        return {"chain": delegate_chain(
            role, body["chain"], bill_id=body.get("bill_id"), product_id=body.get("product_id"),
            expired_fixture=body.get("expired_fixture") is True, environ=service_env)}
    if path == "/fixture/expire":
        if set(body) != {"chain"}:
            raise ValueError
        return {"chain": expire_payment_fixture(role, body["chain"], environ=service_env)}
    status, response = executor.execute(body, preview=path == "/check")
    return {"status": status, "body": response}


def create_server(role, *, bind="127.0.0.1", port=0, api_token=None, environ=None):
    if role not in ROLES:
        raise ValueError("service role is unknown")
    service_env = os.environ if environ is None else environ
    token = api_token if api_token is not None else service_env.get("PORTAUTH_AGENT_SERVICE_TOKEN", "")
    if not isinstance(token, str) or len(token) < 32:
        raise ValueError("PORTAUTH_AGENT_SERVICE_TOKEN must contain at least 32 characters")
    # Fail at startup rather than accepting work and discovering a missing key.
    if role in HANDOFFS:
        load_private_jwk(role, service_env)
    odoo_key = service_env.get("PORTAUTH_AGENT_ODOO_KEY", "")
    if not odoo_key:
        raise ValueError("PORTAUTH_AGENT_ODOO_KEY is required")
    odoo_url = service_env.get("PORTAUTH_ODOO_URL", "http://127.0.0.1:8069").rstrip("/")
    odoo_database = service_env.get("PORTAUTH_ODOO_DATABASE", "portauth_test")
    brenner_url = service_env.get("PORTAUTH_BRENNER_URL", "http://127.0.0.1:8070").rstrip("/")
    executor = ActionExecutor(
        role, odoo_url=odoo_url, odoo_database=odoo_database,
        odoo_key=odoo_key, brenner_url=brenner_url)

    class Handler(BaseHTTPRequestHandler):
        def reply(self, status, value):
            body = json.dumps(value, separators=(",", ":")).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self.reply(200, {"ready": True, "role": role}) if self.path == "/health" else self.reply(404, {"error": "not_found"})

        def do_POST(self):
            supplied = self.headers.get("Authorization", "")
            expected = "Bearer " + token
            if self.path not in {"/delegate", "/fixture/expire", "/perform", "/check"}:
                self.reply(404, {"error": "not_found"})
                return
            if not hmac.compare_digest(supplied, expected):
                self.reply(403, {"error": "unauthorized"})
                return
            try:
                result = _dispatch(role, service_env, executor, self.path, _read_json(self))
            except Exception:
                # Wallet/profile errors can contain task details. Keep the wire
                # error stable and leave diagnosis in private service logs.
                self.reply(400, {"error": "delegation_refused"})
                return
            self.reply(200, result)

        def log_message(self, *_):
            pass

    return ThreadingHTTPServer((bind, port), Handler)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--role", required=True, choices=sorted(ROLES))
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args(argv)
    server = create_server(args.role, bind=args.bind, port=args.port)
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
