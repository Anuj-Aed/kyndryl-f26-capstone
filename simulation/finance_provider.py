"""Finance provider for the WBS bridge: Odoo's admin JSON-2 scenario endpoints.

Configuration and contract: simulation/PROVIDERS.md. Errors never carry a
response body, an exception message or the administrator key.
"""

from __future__ import annotations

import os
from datetime import datetime, timezone

from portauth_chain import profiles
from simulation.clients import IntegrationError, http_json

FINANCE_CAPABILITIES = frozenset(
    {"isolated_seed", "bill_guard", "payment_guard", "state_snapshot", "idempotent_payment"})
REQUEST_FIELDS = frozenset(
    {"namespace", "scenario", "order", "offer", "companies", "products", "journals", "policy", "bill"})
BINDING_FIELDS = frozenset(
    {"namespace", "database", "po_ref", "po_id", "line_id", "bill_id", "original_product_id",
     "substitute_product_id", "journal_ids", "api_keys"})
ISOLATED_BINDING_FIELDS = (BINDING_FIELDS - {"api_keys"}) | {"agent_services"}
STATE_FIELDS = frozenset(
    {"posted_bill_count", "payment_count", "po_unit_price", "product_ref", "bill_total", "bill_state",
     "bill_residual", "payment_total"})

TIMEOUT = 10
PREPARE_TIMEOUT = 60
MODEL = "portauth.finance.scenario"
BILL_ID = "1"


def _call(method, body, *, timeout=TIMEOUT):
    key = os.environ.get("PORTAUTH_FINANCE_ADMIN_KEY", "")
    if not key:
        raise IntegrationError(
            "Configure PORTAUTH_FINANCE_ADMIN_KEY; see docs/odoo-finance.md. No company records were created.")
    url = os.environ.get("PORTAUTH_ODOO_URL", "http://127.0.0.1:8069").rstrip("/")
    database = os.environ.get("PORTAUTH_ODOO_DATABASE", "portauth_test")
    try:
        status, payload = http_json(
            f"{url}/json/2/{MODEL}/{method}", body,
            {"Authorization": "Bearer " + key, "X-Odoo-Database": database}, timeout=timeout)
    except IntegrationError:
        raise
    except Exception:
        # Transport internals can echo URLs, headers or bodies.
        raise IntegrationError(f"Finance {method} request failed") from None
    if status != 200:
        raise IntegrationError(f"Finance {method} failed (HTTP {status})")
    return payload


def _object(payload, fields, method):
    if not isinstance(payload, dict) or set(payload) != fields:
        raise IntegrationError(f"Finance {method} returned an unexpected shape")
    return payload


def _exact_bill_constraints(claims):
    return [c for c in claims.get("constraints", ()) if isinstance(c, dict) and c.get("field") == "billId"]


def _require_exact_bill_profile():
    """The Odoo guards rely on d2/d3 carrying exactly one signed, exact billId constraint."""
    expected = {"type": "StringPatternConstraint", "field": "billId", "matchType": "exact", "pattern": BILL_ID}
    now = datetime.now(timezone.utc)
    try:
        root = profiles.root_claims(profiles.AuthorizationContext("self-check", "1", 50.0, "USD"), now)
        d2 = profiles.d2_claims(profiles.d1_claims(root, now), now, bill_id=BILL_ID)
        d3 = profiles.d3_claims(d2, now)
        ok = all(_exact_bill_constraints(claims) == [expected] for claims in (d2, d3))
    except Exception:
        ok = False
    if not ok:
        raise IntegrationError("Finance dependency missing: the exact-bill profile (d2_claims bill_id) is unavailable")


def preflight() -> dict:
    _require_exact_bill_profile()
    payload = _call("finance_preflight", {})
    if not isinstance(payload, dict) or set(payload) != {"capabilities", "audience", "versions"}:
        raise IntegrationError("Finance preflight returned an unexpected shape")
    capabilities = payload["capabilities"]
    if not isinstance(capabilities, list) or any(not isinstance(c, str) for c in capabilities):
        raise IntegrationError("Finance preflight returned an unexpected shape")
    return {"capabilities": sorted(set(capabilities) & FINANCE_CAPABILITIES),
            "audience": payload["audience"], "versions": payload["versions"]}


def prepare(request: dict) -> dict:
    if not isinstance(request, dict) or set(request) != REQUEST_FIELDS:
        raise IntegrationError("Finance seed request must contain exactly the nine documented fields")
    # This setup creates accounting records and rotates four agent API keys. On
    # a cold or recently restarted Odoo worker it can legitimately take longer
    # than the timeout used by preflight and state reads.
    isolated = os.environ.get("PORTAUTH_AGENT_SERVICES_REQUIRED") == "1"
    method = "prepare_isolated_scenario" if isolated else "prepare_scenario"
    fields = BINDING_FIELDS - {"api_keys"} if isolated else BINDING_FIELDS
    binding = _object(_call(method, {"request": request}, timeout=PREPARE_TIMEOUT), fields, method)
    if isolated:
        binding["agent_services"] = "isolated"
        return _object(binding, ISOLATED_BINDING_FIELDS, method)
    return binding


def snapshot(binding: dict) -> dict:
    namespace = binding.get("namespace") if isinstance(binding, dict) else None
    if not isinstance(namespace, str) or not namespace:
        raise IntegrationError("Finance snapshot requires the binding namespace")
    return _object(_call("scenario_state", {"namespace": namespace}), STATE_FIELDS, "scenario_state")
