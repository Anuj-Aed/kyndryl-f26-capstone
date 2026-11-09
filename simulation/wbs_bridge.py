"""Compose owner-supplied live WBS helpers. No authorization or service doubles.

Provider configuration and exact helper contracts: simulation/PROVIDERS.md.
The six module functions preserve simulation/INTEGRATION.md's public interface.
"""

from __future__ import annotations

import copy
import importlib
import json
import os
import time
from functools import lru_cache

from simulation.buyer.procurement import require_bill_profile
from simulation.clients import ActionResult, IntegrationError, REQUIRED_CAPABILITIES
from simulation.seed import validate_binding, validate_buyer_binding
from simulation.task import validate_snapshot

RESULT_FIELDS = ("status", "constraint", "decision_id", "audit_record_id", "outcome")
FINANCE_FIELDS = {"posted_bill_count", "payment_count", "po_unit_price", "product_ref",
                  "bill_total", "bill_state", "bill_residual", "payment_total"}
VENDOR_FIELDS = {"order_count", "remittance_count", "supplier_total", "remittance_total"}
PROVIDERS = {
    "finance": ("preflight", "prepare", "snapshot"),
    "evidence": ("preflight", "resolve_action", "snapshot", "export_evidence"),
    "vendor": ("preflight", "prepare", "vendor_request", "resolve_action", "snapshot", "export_evidence", "register_chain"),
}
CAPABILITIES = {
    "finance": {"isolated_seed", "bill_guard", "payment_guard", "state_snapshot", "idempotent_payment"},
    "evidence": {"native_evidence", "idempotent_payment"},
    "vendor": {"isolated_seed", "multi_audience_root", "supplier_receiver", "native_evidence", "state_snapshot"},
}


def _json_object(value):
    if not isinstance(value, dict):
        raise IntegrationError("WBS helper must return an object")
    try:
        json.dumps(value, allow_nan=False)
    except (TypeError, ValueError, RecursionError):
        raise IntegrationError("WBS helper returned non-JSON data") from None
    return value


def _receiver(action):
    if action in {"amend", "post", "pay", "pay_repeat"}:
        return "Odoo"
    if action in {"accept", "remit"}:
        return "Brenner"
    raise IntegrationError("unknown simulation action")


def _result(record, receiver, key):
    """Check normalized native fields; do not guess verdicts, IDs or reasons."""
    if not isinstance(record, dict) or not set(RESULT_FIELDS) <= record.keys():
        raise IntegrationError("native lookup is missing result fields")
    if record.get("receiver") != receiver or record.get("idempotency_key") != key:
        raise IntegrationError("native lookup does not match the receiver/key")
    result = ActionResult(**{field: record[field] for field in RESULT_FIELDS})
    if result.status != "ERROR" and receiver == "Odoo" and not result.decision_id:
        raise IntegrationError("Odoo lookup requires a local W7 decision ID")
    if result.status != "ERROR":
        attempts = record.get("attempts")
        if receiver == "Odoo" and (not isinstance(attempts, list) or not attempts
                or any(not isinstance(a, dict) or not isinstance(a.get("outcome"), str) for a in attempts)
                or (attempts[-1]["outcome"] != result.outcome
                    and not (attempts[-1]["outcome"] == "replayed" and result.status == "PERMIT"
                             and result.outcome == "committed"
                             and any(a["outcome"] == "committed" for a in attempts[:-1])))):
            raise IntegrationError("Odoo lookup requires consistent native attempts")
        if result.status == "DENY" and result.outcome != "denied":
            raise IntegrationError("native denial has no final denied outcome")
    return dict(result.__dict__)


class WBSBridge:
    """Composition only. Providers own authenticated reads and durable setup."""

    def __init__(self, finance, evidence, vendor, *, sleeper=time.sleep):
        self.providers = {"finance": finance, "evidence": evidence, "vendor": vendor}
        self.sleeper = sleeper
        self.metadata = None

    def _call(self, owner, method, *args):
        try:
            # A mapper must not mutate the chain subsequently sent in the header,
            # and provider setup must not overwrite another owner's bindings.
            value = getattr(self.providers[owner], method)(*copy.deepcopy(args))
        except Exception:
            # Provider/transport exceptions may contain API keys, JWTs or bodies.
            raise IntegrationError(f"{owner} {method} failed; inspect private native evidence") from None
        return copy.deepcopy(_json_object(value))

    def preflight(self):
        self.metadata = None
        for owner, methods in PROVIDERS.items():
            if any(not callable(getattr(self.providers[owner], name, None)) for name in methods):
                raise IntegrationError(f"{owner} provider is missing required helpers; see simulation/PROVIDERS.md")
        require_bill_profile()
        metadata = {owner: self._call(owner, "preflight") for owner in PROVIDERS}
        versions = {}
        for owner, value in metadata.items():
            caps = value.get("capabilities")
            if not isinstance(caps, list) or any(not isinstance(c, str) for c in caps) or not CAPABILITIES[owner] <= set(caps):
                raise IntegrationError(f"{owner} preflight did not verify required capabilities")
            audience = value.get("audience")
            if not isinstance(audience, str) or not audience.strip():
                raise IntegrationError(f"{owner} preflight must report its actual evaluator audience")
            service_versions = value.get("versions")
            if (not isinstance(service_versions, dict) or not service_versions
                    or any(not isinstance(k, str) or not isinstance(v, str) or not v for k, v in service_versions.items())):
                raise IntegrationError(f"{owner} preflight must report installed versions")
            for name, revision in service_versions.items():
                if name in versions and versions[name] != revision:
                    raise IntegrationError("providers reported conflicting service versions")
                versions[name] = revision
        odoo, vendor = metadata["finance"]["audience"], metadata["vendor"]["audience"]
        if metadata["evidence"]["audience"] != odoo or odoo == vendor:
            raise IntegrationError("providers must agree on Odoo and report distinct receiver audiences")
        self.metadata = {"capabilities": sorted(REQUIRED_CAPABILITIES), "audiences": [odoo, vendor], "versions": versions}
        return copy.deepcopy(self.metadata)

    def _ready(self):
        if self.metadata is None:
            raise IntegrationError("WBS bridge requires successful preflight before use")

    def prepare(self, request, root_credential=None):
        self._ready()
        required = {"namespace", "scenario", "order", "offer", "companies", "products", "journals", "bill", "policy"}
        if not isinstance(request, dict) or set(request) != required:
            raise IntegrationError("seed request must contain only the documented actor inputs")
        buyer = self._call("finance", "prepare", request)
        validate_buyer_binding(buyer, request)
        if "root" in buyer or "unknown_root" in buyer:
            raise IntegrationError("Finance setup must leave root issuance to Vendor")
        # Vendor needs record bindings to issue the root, never buyer API keys.
        public_buyer = {k: buyer[k] for k in ("namespace", "database", "po_ref", "po_id", "line_id", "bill_id",
                                             "original_product_id", "substitute_product_id", "journal_ids") if k in buyer}
        supplier = (self._call("vendor", "prepare", request, public_buyer, self.metadata["audiences"], root_credential)
                    if root_credential else
                    self._call("vendor", "prepare", request, public_buyer, self.metadata["audiences"]))
        if supplier.get("namespace") != request["namespace"]:
            raise IntegrationError("Vendor setup returned a different namespace")
        if (buyer.keys() & supplier.keys()) - {"namespace"}:
            raise IntegrationError("Vendor setup cannot replace buyer bindings")
        binding = {**buyer, **supplier}
        validate_binding(binding, request, self.metadata["audiences"], root_credential=root_credential)
        if request["scenario"]["credential_case"] == "unknown_issuer" and not binding.get("unknown_root"):
            raise IntegrationError("Vendor setup must supply the separate unknown-issuer root")
        return binding

    def register_chain(self, chain):
        self._ready()
        return self._call("vendor", "register_chain", chain)

    def vendor_request(self, action, binding, proposal, chain):
        self._ready()
        if _receiver(action) != "Brenner":
            raise IntegrationError("vendor mapper requires accept or remit")
        return self._call("vendor", "vendor_request", action, binding, proposal, chain)

    def resolve_action(self, action, binding, key, http_status, body):
        self._ready()
        if http_status not in (200, 201, 403):
            raise IntegrationError("HTTP error cannot be treated as an expected policy denial")
        action = "pay" if action == "pay_repeat" else action
        receiver = _receiver(action)
        owner = "evidence" if receiver == "Odoo" else "vendor"
        # Only repeat authenticated native READS; never reissue the mutation.
        for attempt in range(5):
            record = self._call(owner, "resolve_action", action, binding, key, http_status, body)
            if record.get("outcome") not in {"pending", "in_progress", "unknown", None, ""}:
                result = _result(record, receiver, key)
                if http_status == 403 and result["status"] != "DENY":
                    raise IntegrationError("HTTP result disagrees with native authorization evidence")
                return result
            if attempt < 4:
                self.sleeper(0.2)
        raise IntegrationError("native commit visibility remains uncertain; downstream actions stopped")

    def snapshot(self, binding):
        self._ready()
        state = {}
        for owner, fields in (("finance", FINANCE_FIELDS), ("evidence", {"payment_decision_count"}), ("vendor", VENDOR_FIELDS)):
            native = self._call(owner, "snapshot", binding)
            if not fields <= native.keys():
                raise IntegrationError(f"{owner} snapshot is missing required fields")
            state.update({field: native[field] for field in fields})
        return validate_snapshot(state)

    def export_evidence(self, binding, actions):
        self._ready()
        queries = {"Odoo": {}, "Brenner": {}}
        for action in actions:
            receiver = action["receiver"]
            checkpoint = action["checkpoint"]
            if _receiver(checkpoint) != receiver:
                raise IntegrationError("evidence action has an inconsistent receiver")
            key = action["idempotency_key"]
            queries[receiver][key] = {"receiver": receiver, "idempotency_key": key,
                                      "action": "pay" if checkpoint == "pay_repeat" else checkpoint}
        originals, decisions = {}, []
        for receiver, owner in (("Odoo", "evidence"), ("Brenner", "vendor")):
            native = self._call(owner, "export_evidence", binding, list(queries[receiver].values()))
            originals[receiver] = native
            records = native.get("decisions")
            if not isinstance(records, list):
                raise IntegrationError("native export is missing decisions")
            seen = set()
            for record in records:
                if not isinstance(record, dict) or record.get("receiver") != receiver:
                    raise IntegrationError("native export has an inconsistent receiver")
                key = record.get("idempotency_key")
                if not isinstance(key, str) or key not in queries[receiver] or key in seen:
                    raise IntegrationError("native export has unexpected or duplicate logical decisions")
                seen.add(key)
                result = _result(record, receiver, key)
                decisions.append({"receiver": receiver, "idempotency_key": key, **result,
                                  **({"attempts": copy.deepcopy(record["attempts"])} if "attempts" in record else {})})
            if seen != set(queries[receiver]):
                raise IntegrationError("native export is missing requested logical decisions")
        return {"native": originals, "decisions": decisions}


@lru_cache(maxsize=1)
def _load(finance, evidence, vendor):
    modules = []
    for owner, name in zip(PROVIDERS, (finance, evidence, vendor)):
        if not name:
            raise IntegrationError(f"Configure PORTAUTH_SIMULATION_{owner.upper()}_PROVIDER; see simulation/PROVIDERS.md. No company records were created.")
        try:
            modules.append(importlib.import_module(name))
        except Exception:
            raise IntegrationError(f"Cannot import {owner} provider; see simulation/PROVIDERS.md") from None
    return WBSBridge(*modules)


def _configured():
    return _load(*(os.environ.get(f"PORTAUTH_SIMULATION_{owner.upper()}_PROVIDER", "") for owner in PROVIDERS))


def preflight() -> dict:
    return _configured().preflight()


def prepare(request: dict) -> dict:
    return _configured().prepare(request)


def prepare_with_credential(request: dict, root_credential: str) -> dict:
    return _configured().prepare(request, root_credential=root_credential)


def vendor_request(action, binding, proposal, chain) -> dict:
    return _configured().vendor_request(action, binding, proposal, chain)


def resolve_action(action, binding, key, http_status, body) -> dict:
    return _configured().resolve_action(action, binding, key, http_status, body)


def snapshot(binding) -> dict:
    return _configured().snapshot(binding)


def export_evidence(binding, actions) -> dict:
    return _configured().export_evidence(binding, actions)


def register_chain(chain):
    return _configured().register_chain(chain)
