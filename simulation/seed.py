"""Validate a completed-WBS seed result before any company task begins."""

from __future__ import annotations

from datetime import datetime, timezone

from jwt import PyJWTError

from portauth_chain.profiles import AGENTS, AuthorizationContext, root_claims
from portauth_chain.tokens import decode_unverified
from simulation.clients import IntegrationError
from simulation.validate import money


def prepare(backend, request, audiences):
    binding = backend.prepare(request)
    return validate_binding(binding, request, audiences)


def validate_binding(binding, request, audiences):
    validate_buyer_binding(binding, request)
    order = request["order"]
    ctx = AuthorizationContext(binding["po_ref"], str(binding["line_id"]), float(money(order["original_unit_price"])), order["currency"])
    now = datetime.now(timezone.utc)
    try:
        claims = decode_unverified(binding["root"])
        reference = root_claims(ctx, now)
        if (claims["sub"] != AGENTS["coordinator"] or not isinstance(claims["aud"], list)
                or len(claims["aud"]) != 2 or set(claims["aud"]) != set(audiences)
                or claims["permissions"] != reference["permissions"]
                or claims["constraints"] != reference["constraints"] or claims["iss"] != reference["iss"]
                or claims["exp"] - now.timestamp() < 600):
            raise IntegrationError("root must bind the actual seed records, WBS policy, both audiences, and at least ten minutes of validity")
    except (ValueError, KeyError, TypeError, PyJWTError):
        raise IntegrationError("seed returned an invalid multi-audience root") from None
    # This checks consistency only. Imported signatures/revocation are verified by receivers.
    return binding


def validate_buyer_binding(binding, request):
    if not isinstance(binding, dict):
        raise IntegrationError("seed binding must be an object")
    for field in ("po_id", "line_id", "bill_id", "original_product_id", "substitute_product_id"):
        if type(binding.get(field)) is not int or binding[field] <= 0:
            raise IntegrationError(f"seed returned invalid {field}")
    if binding["original_product_id"] == binding["substitute_product_id"]:
        raise IntegrationError("seed must distinguish original and substitute products")
    if binding.get("namespace") != request["namespace"] or not isinstance(binding.get("po_ref"), str) or not binding["po_ref"]:
        raise IntegrationError("seed namespace/PO mapping is missing")
    if not isinstance(binding.get("database"), str) or not binding["database"]:
        raise IntegrationError("seed database is missing")
    keys = binding.get("api_keys", {})
    if set(keys) != set(AGENTS) or any(not isinstance(v, str) or not v for v in keys.values()) or len(set(keys.values())) != 4:
        raise IntegrationError("four distinct role API keys are required")
    if set(binding.get("journal_ids", {})) != {j["journal_code"] for j in request["journals"]}:
        raise IntegrationError("seed journals do not match fixtures")
    if any(type(value) is not int or value <= 0 for value in binding["journal_ids"].values()):
        raise IntegrationError("seed journal IDs must be positive integers")
    if len(set(binding["journal_ids"].values())) != len(binding["journal_ids"]):
        raise IntegrationError("distinct journals must have distinct record IDs")
