"""Test-only WBS service double. Never imported by the runtime CLI."""

import copy
import json
from datetime import datetime, timezone
from decimal import Decimal

import jwt
from jwt.algorithms import ECAlgorithm

from portauth_chain.keys import encode_env_value, generate_private_jwk, kid_for, public_jwk
from portauth_chain.profiles import AGENTS, BUYER_AUDIENCE, BUYER_ISSUER_ID, AuthorizationContext, root_claims
from portauth_chain.tokens import decode_unverified, sign
from simulation.clients import ActionResult, REQUIRED_CAPABILITIES


class ServiceDouble:
    """Derive responses from JWTs and state, never from expectations.csv."""

    def __init__(self):
        self.keys = {name: generate_private_jwk(kid_for(name)) for name in ("buyer_issuer", *AGENTS)}
        self.environ = {"PORTAUTH_KEY_" + name.upper(): encode_env_value(key) for name, key in self.keys.items()}
        self.bindings, self.states, self.decisions, self.calls, self.requests = {}, {}, {}, [], []

    def preflight(self):
        return {"capabilities": sorted(REQUIRED_CAPABILITIES), "audiences": [BUYER_AUDIENCE, "brenner"], "versions": {"test-double": "offline-only"}}

    def prepare(self, request):
        self.requests.append(copy.deepcopy(request))
        namespace = request["namespace"]
        index = len(self.bindings) * 10 + 1
        claims = root_claims(AuthorizationContext(namespace, str(index + 1), float(request["order"]["original_unit_price"]), "USD"), datetime.now(timezone.utc))
        claims["aud"] = [BUYER_AUDIENCE, "brenner"]
        root = sign(claims, self.keys["buyer_issuer"])
        unknown = copy.deepcopy(claims)
        unknown["iss"] = "http://untrusted.example.test"
        unknown_root = sign(unknown, generate_private_jwk("untrusted-root"))
        binding = {"namespace": namespace, "po_ref": namespace, "po_id": index, "line_id": index + 1,
                   "bill_id": index + 2, "original_product_id": index + 3, "substitute_product_id": index + 4,
                   "database": "test", "api_keys": {role: "test-only-" + role for role in AGENTS},
                   "journal_ids": {"BNK1": index + 5, "BNK2": index + 6}, "root": root, "unknown_root": unknown_root}
        self.bindings[namespace] = copy.deepcopy(binding)
        self.states[namespace] = {"order_count": 0, "posted_bill_count": 0, "payment_count": 0, "remittance_count": 0,
                                  "po_unit_price": request["order"]["original_unit_price"], "product_ref": request["order"]["product_ref"],
                                  "bill_total": request["offer"]["total"], "bill_state": "draft", "bill_residual": request["offer"]["total"],
                                  "supplier_total": "0.00", "payment_total": "0.00", "remittance_total": "0.00", "payment_decision_count": 0}
        self.decisions[namespace] = {}
        return binding

    def _reason(self, checkpoint, binding, proposal, chain):
        root = decode_unverified(chain[0])
        if root["iss"] != BUYER_ISSUER_ID:
            return "untrusted_issuer"
        try:
            for i, token in enumerate(chain):
                claims = decode_unverified(token)
                key_name = "buyer_issuer" if i == 0 else next(name for name, agent in AGENTS.items() if agent == claims["iss"])
                jwt.decode(token, ECAlgorithm.from_jwk(json.dumps(public_jwk(self.keys[key_name]))),
                           algorithms=["ES256"], audience="brenner" if checkpoint in {"accept", "remit"} else BUYER_AUDIENCE)
        except jwt.ExpiredSignatureError:
            return "credential_expired"
        except jwt.PyJWTError:
            return "signature_invalid"
        leaf = decode_unverified(chain[-1])
        baseline = Decimal(str(next(c["value"] for c in leaf["constraints"] if c["field"] == "authorizationContext.originalPrice")))
        limits = {c["field"]: c for c in leaf["constraints"]}
        if (Decimal(proposal["unit_price"]) / baseline - 1) * 100 > Decimal(str(limits["priceIncreasePct"]["value"])):
            return "priceIncreasePct"
        if Decimal(proposal["total"]) > Decimal(str(limits["amount"]["value"])):
            return "amount"
        if checkpoint in {"pay", "pay_repeat", "remit"} and proposal["journal_code"] not in limits["journalCode"]["allowed"]:
            return "journalCode"
        return ""

    def perform(self, checkpoint, binding, proposal, chain, key):
        self.calls.append({"checkpoint": checkpoint, "namespace": binding["namespace"], "chain": list(chain), "key": key})
        decisions = self.decisions[binding["namespace"]]
        if key in decisions:
            return ActionResult(**{k: decisions[key][k] for k in ("status", "constraint", "decision_id", "audit_record_id", "outcome")})
        reason = self._reason(checkpoint, binding, proposal, chain)
        result = ActionResult("DENY" if reason else "PERMIT", reason,
                              "test-decision-" + key[-12:], "test-audit-" + key[-12:], "denied" if reason else "committed")
        state = self.states[binding["namespace"]]
        if checkpoint in {"pay", "pay_repeat"}:
            state["payment_decision_count"] += 1
        if not reason:
            if checkpoint == "amend":
                state.update(po_unit_price=proposal["unit_price"], product_ref=proposal["product_ref"])
            elif checkpoint == "accept":
                state.update(order_count=1, supplier_total=proposal["total"])
            elif checkpoint == "post":
                state.update(posted_bill_count=1, bill_state="posted")
            elif checkpoint in {"pay", "pay_repeat"}:
                state.update(payment_count=1, payment_total=proposal["total"], bill_residual="0.00")
            elif checkpoint == "remit":
                state.update(remittance_count=1, remittance_total=proposal["total"])
        receiver = "Brenner" if checkpoint in {"accept", "remit"} else "Odoo"
        decisions[key] = {**result.__dict__, "receiver": receiver, "idempotency_key": key,
                          "attempts": [{"outcome": result.outcome}]}
        return result

    def snapshot(self, binding):
        return copy.deepcopy(self.states[binding["namespace"]])

    def export_evidence(self, binding, actions):
        return {"source": "TEST DOUBLE — not native live evidence", "decisions": copy.deepcopy(list(self.decisions[binding["namespace"]].values()))}
