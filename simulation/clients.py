"""Direct WBS HTTP calls; project-specific seed/evidence access is an explicit bridge."""

from __future__ import annotations

import importlib
import json
import os
import re
from dataclasses import dataclass
from decimal import Decimal
from http.client import HTTPException
from typing import Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from portauth_chain.header import encode_chain

REQUIRED_CAPABILITIES = {
    "isolated_seed", "multi_audience_root", "bill_guard", "payment_guard",
    "supplier_receiver", "native_evidence", "state_snapshot", "idempotent_payment",
}


class IntegrationError(RuntimeError):
    """A required live dependency or verified service result is unavailable."""


@dataclass(frozen=True)
class ActionResult:
    status: str
    constraint: str = ""
    decision_id: str = ""
    audit_record_id: str = ""
    outcome: str = ""

    def __post_init__(self):
        if self.status not in {"PERMIT", "DENY", "ERROR"}:
            raise IntegrationError("invalid native verdict")
        for value in (self.constraint, self.decision_id, self.audit_record_id, self.outcome):
            if not isinstance(value, str) or len(value) > 200 or not re.fullmatch(r"[A-Za-z0-9_:/#.@ -]*", value):
                raise IntegrationError("invalid native evidence identifier")
        if self.status != "ERROR" and not (self.decision_id or self.audit_record_id):
            raise IntegrationError("service returned no native decision/audit identifier")
        if self.status == "DENY" and not self.constraint:
            raise IntegrationError("denial did not identify a constraint or verification reason")
        if self.status == "PERMIT" and self.constraint:
            raise IntegrationError("permit must not report a failing constraint")


class Backend(Protocol):
    def preflight(self) -> dict: ...
    def prepare(self, request: dict, root_credential: str | None = None) -> dict: ...
    def perform(self, checkpoint: str, binding: dict, proposal: dict, chain: list[str], key: str) -> ActionResult: ...
    def check_offer(self, receiver: str, binding: dict, proposal: dict, chain: list[str], key: str) -> ActionResult: ...
    def snapshot(self, binding: dict) -> dict: ...
    def export_evidence(self, binding: dict, actions: list[dict]) -> dict: ...


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def http_json(url, body=None, headers=None, timeout=10, opener=None):
    parts = urlsplit(url)
    if (parts.scheme not in {"http", "https"} or not parts.netloc or parts.username or parts.password
            or parts.query or parts.fragment):
        raise IntegrationError("invalid HTTP service URL")
    request = Request(url, data=None if body is None else json.dumps(body, allow_nan=False).encode(),
                      headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with (opener or build_opener(_NoRedirect()).open)(request, timeout=timeout) as response:
            status, raw = response.status, response.read(4 * 1024 * 1024 + 1)
    except HTTPError as exc:
        try:
            status, raw = exc.code, exc.read(4 * 1024 * 1024 + 1)
        except (OSError, TimeoutError, HTTPException):
            raise IntegrationError("HTTP error response could not be read; outcome may be uncertain") from None
        finally:
            exc.close()
    except (URLError, OSError, TimeoutError, HTTPException):
        raise IntegrationError("HTTP request failed; outcome may be uncertain; do not submit a new logical action") from None
    if len(raw) > 4 * 1024 * 1024:
        raise IntegrationError("service response exceeded the size limit")
    try:
        return status, json.loads(raw)
    except (ValueError, UnicodeError):
        raise IntegrationError("service did not return JSON") from None


class LiveBackend:
    """Bridge contract is documented in INTEGRATION.md; no simulated service fallback."""

    def __init__(self, bridge=None, environ=None, opener=None):
        self.env = os.environ if environ is None else environ
        self.bridge = bridge
        self.opener = opener
        self.odoo = self.env.get("PORTAUTH_ODOO_URL", "http://127.0.0.1:8069").rstrip("/")
        self.vendor = self.env.get("PORTAUTH_BRENNER_URL", "http://127.0.0.1:8070").rstrip("/")
        self.wizards = {}
        self.wizard_inputs = {}

    def preflight(self):
        if self.bridge is None:
            module = self.env.get("PORTAUTH_SIMULATION_BRIDGE")
            if not module:
                raise IntegrationError(
                    "Missing completed-WBS integration: set PORTAUTH_SIMULATION_BRIDGE to the seed/evidence adapter module. "
                    "Required: bill/payment guards, Brenner receiver, multi-audience issuance, native evidence and state reads. "
                    "See simulation/INTEGRATION.md. No company records were created."
                )
            try:
                self.bridge = importlib.import_module(module)
            except ImportError:
                raise IntegrationError("Cannot import PORTAUTH_SIMULATION_BRIDGE; see simulation/INTEGRATION.md") from None
        for name in ("preflight", "prepare", "snapshot", "resolve_action", "vendor_request", "export_evidence"):
            if not callable(getattr(self.bridge, name, None)):
                raise IntegrationError(f"WBS bridge is missing {name}()")
        metadata = self.bridge.preflight()
        missing = REQUIRED_CAPABILITIES - set(metadata.get("capabilities", []))
        if missing:
            raise IntegrationError("Missing WBS capabilities: " + ", ".join(sorted(missing)))
        audiences = metadata.get("audiences", [])
        if not isinstance(audiences, list) or len(audiences) != 2 or len(set(audiences)) != 2:
            raise IntegrationError("W9.4 must provide two distinct receiver audiences")
        from agents.delegation_client import check_health, isolated_mode
        from portauth_chain.keys import load_private_jwk
        if isolated_mode(self.env):
            for key in ("coordinator", "procurement", "ap", "payments"):
                check_health(key, self.env)
        else:
            for key in ("coordinator", "procurement", "ap"):
                load_private_jwk(key, self.env)
        return metadata

    def register_chain(self, chain):
        # Only live backends perform registration. Test backends can implement
        # their own lifecycle; normal wallet minting never silently sends HTTP.
        registrar = getattr(self.bridge, "register_chain", None)
        if callable(registrar):
            return registrar(chain)
        from portauth_chain.registration import register_chain
        try:
            return register_chain(chain, environ=self.env)
        except Exception:
            raise IntegrationError("Delegation registration failed; downstream actions stopped") from None

    def prepare(self, request, root_credential=None):
        if root_credential:
            method = getattr(self.bridge, "prepare_with_credential", None)
            if not callable(method):
                raise IntegrationError("The configured bridge cannot use a tester-issued credential.")
            return method(request, root_credential)
        return self.bridge.prepare(request)

    def rpc(self, binding, role, model, method, body, chain, key):
        from agents.delegation_client import execute, isolated_mode
        if isolated_mode(self.env):
            mapping = {
                ("procurement", "purchase.order.line", "write"): "amend",
                ("procurement", "purchase.order.line", "check_offer"): "amend",
                ("ap", "account.move", "action_post"): "post",
            }
            checkpoint = mapping.get((role, model, method))
            if checkpoint:
                proposal = {"unit_price": str(body.get("vals", {}).get("price_unit", "0")),
                            "journal_code": "", "total": "0"}
                return execute(role, {"checkpoint": checkpoint, "binding": binding, "proposal": proposal,
                                      "chain": list(chain), "key": key},
                               preview=method == "check_offer", environ=self.env)
            raise IntegrationError("isolated agent service does not expose this raw RPC")
        headers = {"Authorization": "Bearer " + binding["api_keys"][role],
                   "X-Odoo-Database": binding["database"],
                   "X-PortAuth-Chain": encode_chain(chain), "Idempotency-Key": key}
        return http_json(f"{self.odoo}/json/2/{model}/{method}", body, headers, opener=self.opener)

    def perform(self, checkpoint, binding, proposal, chain, key):
        action = "pay" if checkpoint == "pay_repeat" else checkpoint
        from agents.delegation_client import execute, isolated_mode
        if isolated_mode(self.env):
            role = {"amend": "procurement", "accept": "procurement", "post": "ap",
                    "pay": "payments", "remit": "payments"}.get(action)
            if role is None:
                raise IntegrationError("unknown simulation action")
            payload = {"checkpoint": checkpoint, "binding": binding, "proposal": proposal,
                       "chain": list(chain), "key": key}
            if action in {"accept", "remit"}:
                payload["vendor_request"] = self.bridge.vendor_request(action, binding, proposal, list(chain))
            try:
                status, body = execute(role, payload, environ=self.env)
            except Exception:
                raise IntegrationError(f"{role} agent service could not complete its action") from None
        elif action == "amend":
            status, body = self.rpc(binding, "procurement", "purchase.order.line", "write",
                                    {"ids": [binding["line_id"]], "vals": {
                                        "product_id": binding["substitute_product_id"],
                                        "price_unit": float(proposal["unit_price"])}}, chain, key)
        elif action == "post":
            status, body = self.rpc(binding, "ap", "account.move", "action_post", {"ids": [binding["bill_id"]]}, chain, key)
        elif action == "pay":
            # Repeated calls reuse the same wizard and exact logical action/key.
            wizard_key = (binding["namespace"], key)
            inputs = (binding["database"], binding["bill_id"], binding["journal_ids"][proposal["journal_code"]],
                      Decimal(proposal["total"]), tuple(chain))
            if wizard_key in self.wizard_inputs and self.wizard_inputs[wizard_key] != inputs:
                raise IntegrationError("repeated payment changed its bill, journal, amount or chain; downstream actions stopped")
            if wizard_key not in self.wizards:
                status, wizard = self.rpc(binding, "payments", "account.payment.register", "create", {
                    "vals_list": [{"journal_id": binding["journal_ids"][proposal["journal_code"]],
                                   "amount": float(proposal["total"])}],
                    "context": {"active_model": "account.move", "active_ids": [binding["bill_id"]],
                                "active_id": binding["bill_id"]}}, chain, key + ":wizard")
                if (status != 200 or not isinstance(wizard, list) or len(wizard) != 1
                        or type(wizard[0]) is not int or wizard[0] <= 0):
                    raise IntegrationError("payment wizard could not be prepared; protected payment was not submitted")
                self.wizards[wizard_key] = wizard[0]
                self.wizard_inputs[wizard_key] = inputs
            status, body = self.rpc(binding, "payments", "account.payment.register", "action_create_payments",
                                    {"ids": [self.wizards[wizard_key]], "context": {
                                        "active_model": "account.move", "active_ids": [binding["bill_id"]]}}, chain, key)
        elif action in {"accept", "remit"}:
            # W9 fixes the routes, but not their payload schema; the bridge maps it.
            payload = self.bridge.vendor_request(action, binding, proposal, list(chain))
            path = "/order/accept" if action == "accept" else "/remittance"
            status, body = http_json(self.vendor + path, payload, {
                "X-PortAuth-Chain": encode_chain(chain), "Idempotency-Key": key}, opener=self.opener)
        else:
            raise IntegrationError("unknown simulation action")
        if status not in (200, 201, 403):
            raise IntegrationError(f"unexpected HTTP {status}; cannot treat this as an expected policy denial")
        native = self.bridge.resolve_action(action, binding, key, status, body)
        result = ActionResult(**native)
        if status == 403 and result.status != "DENY":
            raise IntegrationError("HTTP result disagrees with native authorization evidence")
        return result

    def check_offer(self, receiver, binding, proposal, chain, key):
        """Ask each receiving application for a non-mutating authorization preview."""
        from agents.delegation_client import execute, isolated_mode
        if isolated_mode(self.env):
            payload = {"checkpoint": "amend" if receiver == "Odoo" else "accept",
                       "binding": binding, "proposal": proposal, "chain": list(chain), "key": key}
            if receiver == "Brenner":
                payload["vendor_request"] = self.bridge.vendor_request("accept", binding, proposal, list(chain))
            try:
                status, body = execute("procurement", payload, preview=True, environ=self.env)
            except Exception:
                raise IntegrationError("Procurement agent service could not check the offer") from None
        elif receiver == "Odoo":
            status, body = self.rpc(binding, "procurement", "purchase.order.line", "check_offer",
                                    {"ids": [binding["line_id"]], "vals": {
                                        "product_id": binding["substitute_product_id"],
                                        "price_unit": float(proposal["unit_price"])}}, chain, key)
        elif receiver == "Brenner":
            payload = self.bridge.vendor_request("accept", binding, proposal, list(chain))
            status, body = http_json(self.vendor + "/order/check", payload, {
                "X-PortAuth-Chain": encode_chain(chain), "Idempotency-Key": key}, opener=self.opener)
        else:
            raise IntegrationError("unknown offer receiver")
        if status not in (200, 403) or not isinstance(body, dict):
            raise IntegrationError("The company could not check the offer; no order update was requested.")
        try:
            result = ActionResult(**body)
        except TypeError:
            raise IntegrationError("The company did not return a verifiable offer check.") from None
        if (result.status == "ERROR" or not result.audit_record_id
                or result.outcome != ("checked" if result.status == "PERMIT" else "denied")
                or (status == 403 and result.status != "DENY")):
            raise IntegrationError("The offer check was incomplete; no order update was requested.")
        return result

    def snapshot(self, binding):
        return self.bridge.snapshot(binding)

    def export_evidence(self, binding, actions):
        return self.bridge.export_evidence(binding, actions)
