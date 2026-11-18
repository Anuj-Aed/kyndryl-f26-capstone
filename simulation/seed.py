"""Validate a completed-WBS seed result before any company task begins."""

from __future__ import annotations

from datetime import datetime, timezone

from jwt import PyJWTError

from portauth_chain.profiles import AGENTS, BUYER_ISSUER_ID, AuthorizationContext, root_claims
from portauth_chain.tokens import decode_unverified
from simulation.clients import IntegrationError
from simulation.validate import money


def prepare(backend, request, audiences, root_credential=None):
    binding = (backend.prepare(request, root_credential=root_credential) if root_credential
               else backend.prepare(request))
    return validate_binding(binding, request, audiences, root_credential=root_credential)


def validate_binding(binding, request, audiences, root_credential=None):
    validate_buyer_binding(binding, request)
    order = request["order"]
    ctx = AuthorizationContext(binding["po_ref"], str(binding["line_id"]), float(money(order["original_unit_price"])), order["currency"])
    now = datetime.now(timezone.utc)
    try:
        claims = decode_unverified(binding["root"])
        if root_credential:
            permissions = claims.get("permissions")
            constraints = claims.get("constraints")
            audience = claims.get("aud")
            vendor_limits = [c for c in constraints if c.get("type") == "EnumeratedListConstraint"
                             and c.get("field") == "vendorRef"]
            limits = [c for c in constraints if c.get("field") == "amount" and c.get("operator") == "lte"]
            if (claims.get("iss") != BUYER_ISSUER_ID
                    or claims.get("sub") != AGENTS["procurement"]
                    or not isinstance(audience, list) or set(audience) != set(audiences)
                    or not {"purchase_order:write_line", "vendor_order:submit"} <= set(permissions)
                    or len(vendor_limits) != 1 or not isinstance(vendor_limits[0].get("allowed"), list)
                    or len(vendor_limits[0]["allowed"]) != 1
                    or not isinstance(vendor_limits[0]["allowed"][0], str)
                    or not vendor_limits[0]["allowed"][0]
                    or len(limits) != 1 or limits[0].get("currency") != order["currency"]
                    or not isinstance(limits[0].get("value"), (int, float))
                    or isinstance(limits[0].get("value"), bool) or limits[0]["value"] <= 0
                    or type(claims.get("exp")) is not int or claims["exp"] <= now.timestamp()):
                raise IntegrationError("issued grant must name the procurement agent, both companies, one allowed vendor, an order limit, and a future expiry")
        else:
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
    if binding.get("agent_services") == "isolated":
        if "api_keys" in binding:
            raise IntegrationError("isolated bindings must not expose role API keys")
    else:
        keys = binding.get("api_keys", {})
        if set(keys) != set(AGENTS) or any(not isinstance(v, str) or not v for v in keys.values()) or len(set(keys.values())) != 4:
            raise IntegrationError("four distinct role API keys are required")
    if set(binding.get("journal_ids", {})) != {j["journal_code"] for j in request["journals"]}:
        raise IntegrationError("seed journals do not match fixtures")
    if any(type(value) is not int or value <= 0 for value in binding["journal_ids"].values()):
        raise IntegrationError("seed journal IDs must be positive integers")
    if len(set(binding["journal_ids"].values())) != len(binding["journal_ids"]):
        raise IntegrationError("distinct journals must have distinct record IDs")
