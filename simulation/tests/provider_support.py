"""Contract doubles for the unmerged Finance/Evidence/Vendor packages only."""

import copy
import inspect
from datetime import datetime, timezone
from unittest.mock import patch

from portauth_chain import profiles
from simulation.clients import IntegrationError
from simulation.tests.support import ServiceDouble
from simulation.wbs_bridge import CAPABILITIES, FINANCE_FIELDS, VENDOR_FIELDS
from simulation.validate import Dataset


def request_for(scenario="S01", namespace="bridge-test"):
    from simulation.supplier.sales import offer_quote
    data = Dataset()
    case = data.scenarios[scenario]
    order = data.index("buyer/orders")[case["order_template_id"]]
    offer = data.index("supplier/offers")[case["offer_id"]]
    quote = offer_quote(offer, data.index("supplier/messages", "offer_id")[offer["offer_id"]],
                        data.tables["supplier/catalog"], data.tables["shared/products"], int(order["quantity"]))
    quote["journal_code"] = case["journal_code"]
    return {"namespace": namespace, "scenario": case, "order": order, "offer": quote,
            "companies": data.tables["shared/companies"], "products": data.tables["shared/products"],
            "journals": data.tables["buyer/journals"], "policy": data.policy,
            "bill": next(b for b in data.tables["buyer/bills"] if b["order_template_id"] == order["order_template_id"])}


def install_bill_profile_double(test):
    """Use the real Finance profile when available; otherwise mock its contract.

    This deliberately lives under tests. Production fails preflight rather than
    synthesizing the missing Finance owner's exact-bill profile extension.
    """
    original = profiles.d2_claims
    try:
        inspect.signature(original).bind({}, datetime.now(timezone.utc), bill_id="1")
        return
    except TypeError:
        pass

    def d2(parent, now, *, bill_id=None):
        claims = original(parent, now)
        if bill_id is not None:
            claims["constraints"].append({"type": "StringPatternConstraint", "field": "billId",
                                          "matchType": "exact", "pattern": bill_id})
        return claims

    patcher = patch.object(profiles, "d2_claims", d2)
    patcher.start()
    test.addCleanup(patcher.stop)


class Providers:
    def __init__(self):
        self.service = ServiceDouble()
        self.calls = []
        owner = self

        class Finance:
            def preflight(self):
                owner.calls.append(("finance", "preflight"))
                return {"capabilities": sorted(CAPABILITIES["finance"]), "audience": profiles.BUYER_AUDIENCE,
                        "versions": {"odoo": "test-only"}}

            def prepare(self, request):
                owner.calls.append(("finance", "prepare", copy.deepcopy(request)))
                result = owner.service.prepare(request)
                return {k: v for k, v in result.items() if k not in {"root", "unknown_root"}}

            def snapshot(self, binding):
                state = owner.service.snapshot(binding)
                return {k: state[k] for k in FINANCE_FIELDS}

        class Evidence:
            def preflight(self):
                owner.calls.append(("evidence", "preflight"))
                return {"capabilities": sorted(CAPABILITIES["evidence"]), "audience": profiles.BUYER_AUDIENCE,
                        "versions": {"evidence": "test-only"}}

            def resolve_action(self, action, binding, key, status, body):
                owner.calls.append(("evidence", "resolve_action", action, key))
                return copy.deepcopy(owner.service.decisions[binding["namespace"]].get(key, {}))

            def snapshot(self, binding):
                return {"payment_decision_count": owner.service.snapshot(binding)["payment_decision_count"]}

            def export_evidence(self, binding, actions):
                owner.calls.append(("evidence", "export_evidence", actions))
                native = owner.service.decisions[binding["namespace"]]
                return {"decisions": [copy.deepcopy(native[a["idempotency_key"]]) for a in actions],
                        "raw": {"chain": ["private-native-chain"], "issuer": "test-only", "permissions": ["test:only"]}}

        class Vendor:
            def preflight(self):
                owner.calls.append(("vendor", "preflight"))
                return {"capabilities": sorted(CAPABILITIES["vendor"]), "audience": "brenner",
                        "versions": {"receiver": "test-only"}}

            def prepare(self, request, buyer_binding, audiences):
                owner.calls.append(("vendor", "prepare", request, buyer_binding, audiences))
                native = owner.service.bindings[request["namespace"]]
                return {"namespace": request["namespace"], "root": native["root"], "unknown_root": native["unknown_root"],
                        "supplier_offer_ref": request["namespace"] + "-offer"}

            def register_chain(self, chain):
                return {"registered": True}

            def vendor_request(self, action, binding, proposal, chain):
                owner.calls.append(("vendor", "vendor_request", action, list(chain)))
                state = owner.service.snapshot(binding)
                if action == "remit" and state["payment_count"] != 1:
                    raise IntegrationError("no observed payment")
                return {"namespace": binding["namespace"], "proposal": proposal, "credentials": chain,
                        "payment_ref": "observed-test-payment" if action == "remit" else ""}

            def resolve_action(self, action, binding, key, status, body):
                owner.calls.append(("vendor", "resolve_action", action, key))
                return copy.deepcopy(owner.service.decisions[binding["namespace"]].get(key, {}))

            def snapshot(self, binding):
                state = owner.service.snapshot(binding)
                return {k: state[k] for k in VENDOR_FIELDS}

            def export_evidence(self, binding, actions):
                owner.calls.append(("vendor", "export_evidence", actions))
                native = owner.service.decisions[binding["namespace"]]
                return {"decisions": [copy.deepcopy(native[a["idempotency_key"]]) for a in actions],
                        "raw": {"signed_audit": "private-test-audit"}}

        self.finance, self.evidence, self.vendor = Finance(), Evidence(), Vendor()
