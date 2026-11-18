"""Additional signed attacks, shared by offline contracts and live evaluation.

The matrix starts with every engine-applicable boundary fixture and extends it
with focused delegation attacks. Counts are derived by the runner so adding a
fixture cannot leave an outdated acceptance threshold behind.
"""
from portauth_chain.fixtures import DENY_FIXTURES, INGRESS_ENFORCED, DenyFixture, _mutating


def _change(index, field, **changes):
    def mutate(claims, now):
        next(c for c in claims[index]["constraints"] if c["field"] == field).update(changes)
    return mutate


def _drop(index, field):
    def mutate(claims, now):
        claims[index]["constraints"] = [c for c in claims[index]["constraints"] if c["field"] != field]
    return mutate


def _permission(index, permission):
    def mutate(claims, now):
        claims[index]["permissions"].append(permission)
    return mutate


_EXTRA = (
    ("retarget_line", "AP cannot change the signed PO line.", _change(2, "authorizationContext.lineId", pattern="999999")),
    ("add_currency", "AP cannot add EUR to a USD credential.", _change(2, "authorizationContext.currency", allowed=["USD", "EUR"])),
    ("invert_amount_limit", "AP cannot turn an amount ceiling into a floor.", _change(2, "amount", operator="gte")),
    ("payments_add_vendor", "Payments cannot add a vendor to AP's allowlist.", _change(3, "vendorRef", allowed=["V-VENDOR", "V-OTHER"])),
    ("payments_drop_amount", "Payments cannot remove the inherited amount ceiling.", _drop(3, "amount")),
    ("payments_drop_po", "Payments cannot remove the PO binding.", _drop(3, "authorizationContext.poId")),
    ("payments_drop_line", "Payments cannot remove the line binding.", _drop(3, "authorizationContext.lineId")),
    ("payments_drop_currency", "Payments cannot remove the currency binding.", _drop(3, "authorizationContext.currency")),
    ("payments_drop_original_price", "Payments cannot remove the original price binding.", _drop(3, "authorizationContext.originalPrice")),
    ("payments_drop_price_cap", "Payments cannot remove the price increase ceiling.", _drop(3, "priceIncreasePct")),
    ("payments_add_vendor_order", "Payments cannot regain Procurement's vendor-order permission.", _permission(3, "vendor_order:submit")),
    ("payments_add_admin", "Payments cannot grant itself an administrator permission.", _permission(3, "system:admin")),
)

ADVERSARIAL_CASES = tuple(f for f in DENY_FIXTURES if f.name not in INGRESS_ENFORCED) + tuple(
    DenyFixture(name, proves, "delegation_widened", _mutating(mutate)) for name, proves, mutate in _EXTRA
)
