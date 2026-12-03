"""One company workflow, with visible action starts, heartbeats, and verified outcomes."""

from __future__ import annotations

import hashlib
import threading
import time
from datetime import datetime, timezone
from decimal import Decimal

from portauth_chain.delegator import Delegator
from portauth_chain.keys import load_private_jwk
from portauth_chain.profiles import AGENTS
from portauth_chain.tokens import decode_unverified
from portauth_chain.wallet import Wallet
from simulation.clients import IntegrationError
from simulation.narration import ACTION_LABELS, action_description, action_result
from simulation.validate import COUNTS

SNAPSHOT_FIELDS = set(COUNTS) | {"po_unit_price", "product_ref", "bill_total", "bill_state", "bill_residual",
                                 "supplier_total", "payment_total", "remittance_total", "payment_decision_count"}


def checked_snapshot(backend, binding):
    return validate_snapshot(backend.snapshot(binding))


def validate_snapshot(state):
    if not isinstance(state, dict) or not SNAPSHOT_FIELDS <= state.keys():
        raise IntegrationError("native snapshot is missing required business-state fields")
    for field in (*COUNTS, "payment_decision_count"):
        if type(state[field]) is not int or state[field] < 0:
            raise IntegrationError("native business counts must be nonnegative integers")
    for field in ("po_unit_price", "bill_total", "bill_residual", "supplier_total", "payment_total", "remittance_total"):
        try:
            number = Decimal(state[field])
            if not isinstance(state[field], str) or not number.is_finite() or number < 0:
                raise ValueError
        except (ValueError, ArithmeticError, TypeError):
            raise IntegrationError("native snapshot contains an invalid amount") from None
    if state["bill_state"] not in {"draft", "posted"} or not isinstance(state["product_ref"], str):
        raise IntegrationError("native snapshot has invalid product/bill state")
    return {key: state[key] for key in SNAPSHOT_FIELDS}


class Task:
    def __init__(self, *, scenario, order, policy, proposal, binding, backend, events, environ, pace=0, step_control=None):
        self.scenario, self.order, self.policy, self.proposal = scenario, order, policy, proposal
        self.binding, self.backend, self.events, self.environ = binding, backend, events, environ
        self.id = scenario["scenario_id"]
        self.chain = [binding["root"]]
        self.actions = []
        self.pace = pace
        self.step_control = step_control
        self.increase = f"{(Decimal(proposal['unit_price']) / Decimal(order['original_unit_price']) - 1) * 100:.1f}"

    def require_committed(self, *checkpoints):
        for checkpoint in checkpoints:
            matches = [a for a in self.actions if a["checkpoint"] == checkpoint]
            if not matches or matches[-1]["status"] != "PERMIT" or matches[-1]["outcome"] != "committed":
                raise IntegrationError("handoff requires committed predecessor actions")

    def require_role(self, role, *, bill_bound=False):
        # Local handoff consistency only; the receivers verify the full chain.
        claims = decode_unverified(self.chain[-1])
        if claims.get("sub") != AGENTS[role]:
            raise IntegrationError("role does not own the handed-off credential")
        if bill_bound:
            bindings = [c for c in claims.get("constraints", []) if c.get("field") == "billId"]
            expected = {"type": "StringPatternConstraint", "field": "billId",
                        "matchType": "exact", "pattern": str(self.binding["bill_id"])}
            if bindings != [expected]:
                raise IntegrationError("financial handoff must bind the exact bill")

    def wait_step(self, *, role, label, message, kind, receiver=''):
        if self.step_control is not None:
            self.step_control.wait(scenario=self.id, role=role, label=label,
                                   message=message, kind=kind, receiver=receiver)

    def delegate(self, parent_role, child_role, builder, **profile_fields):
        names = {'coordinator': 'Coordinator', 'procurement': 'Procurement', 'ap': 'Accounts Payable', 'payments': 'Payments'}
        from portauth_chain.profiles import PRICE_INCREASE_CAP_PCT, PAYMENT_AMOUNT_CAP, PAYMENT_JOURNALS, PAYMENT_WINDOW
        notes = {
            'procurement': f'The Coordinator gives Procurement signed proof of permission to handle this purchase. Procurement must keep the original restrictions and may increase the price by at most {PRICE_INCREASE_CAP_PCT}%.',
            'ap': 'Procurement passes this purchase to Accounts Payable with permission restricted to this specific bill. The new permission no longer allows purchase-order changes or supplier-order submission.',
            'payments': f'Accounts Payable gives Payments permission to pay this bill and notify Brenner. Payments cannot finalize bills; it may pay at most ${PAYMENT_AMOUNT_CAP:,} using bank account {", ".join(PAYMENT_JOURNALS)}, within {int(PAYMENT_WINDOW.total_seconds() / 60)} minutes or the earlier original expiry.'}
        self.wait_step(role='Caldwell / ' + names[parent_role], label='Pass limited permission to ' + names[child_role],
                       message=notes[child_role] + ' All earlier restrictions still apply; the next team cannot grant itself more authority.',
                       kind='delegation')
        from agents.delegation_client import delegate as remote_delegate, is_configured
        if is_configured(parent_role, self.environ):
            bill_id = profile_fields.get("bill_id") if parent_role == "procurement" else None
            product_id = self.binding.get("substitute_product_id") if parent_role == "coordinator" else None
            self.chain = remote_delegate(
                parent_role, self.chain, bill_id=bill_id, product_id=product_id, environ=self.environ)
            if decode_unverified(self.chain[-1]).get("sub") != AGENTS[child_role]:
                raise IntegrationError("delegation service returned the wrong child identity")
        else:
            # Local mode remains available for unit tests and offline fixture
            # generation. Hosted deployments configure role-owned services.
            wallet = Wallet(list(self.chain), parent_role, load_private_jwk(parent_role, self.environ))
            now = datetime.now(timezone.utc)
            if parent_role == "coordinator":
                profile_fields["product_id"] = self.binding["substitute_product_id"]
            profile = builder(wallet.parent_claims, now, **profile_fields)
            Delegator(wallet).mint_child(
                AGENTS[child_role], profile["permissions"], profile["constraints"], now, profile["exp"])
            self.chain = list(wallet.chain)
        # Unknown-root probes deliberately reach the receiver without trying to
        # activate their untrusted authority in Caldwell's registry.
        from portauth_chain.profiles import BUYER_ISSUER_ID
        registrar = getattr(self.backend, "register_chain", None)
        if callable(registrar) and decode_unverified(self.chain[0]).get("iss") == BUYER_ISSUER_ID:
            registrar(list(self.chain))

    def perform(self, checkpoint, role, receiver):
        description = action_description(self, checkpoint)
        self.wait_step(role=role, label=ACTION_LABELS[checkpoint], message=description,
                       kind='action', receiver=receiver)
        logical_action = "pay" if checkpoint == "pay_repeat" else checkpoint
        # Keep the run identifier readable in native authorization decisions so
        # a UAT auditor can find this action chain without private runtime files.
        run_id = self.binding['namespace'].rsplit('-', 1)[0]
        suffix = hashlib.sha256(f"{self.binding['namespace']}:{receiver}:{logical_action}".encode()).hexdigest()[:16]
        key = f"sim:{run_id}:{receiver.lower()}:{logical_action}:{suffix}"
        before = checked_snapshot(self.backend, self.binding)
        self.events.emit(self.id, role, "START", description, checkpoint=checkpoint, receiver=receiver, idempotency_key=key)
        if self.pace:
            time.sleep(self.pace)
        stop = threading.Event()

        def heartbeat():
            while not stop.wait(2):
                self.events.emit(self.id, role, "WAIT", f"Waiting for {receiver} to finish checking and processing the request. The next step has not started.", checkpoint=checkpoint)

        thread = threading.Thread(target=heartbeat, daemon=True)
        thread.start()
        start = time.monotonic()
        try:
            result = self.backend.perform(checkpoint, self.binding, self.proposal, list(self.chain), key)
        finally:
            stop.set()
            thread.join()
        after = checked_snapshot(self.backend, self.binding)
        self.actions.append({"checkpoint": checkpoint, "receiver": receiver, "idempotency_key": key,
                             "status": result.status, "constraint": result.constraint,
                             "decision_id": result.decision_id, "audit_record_id": result.audit_record_id,
                             "outcome": result.outcome, "latency_ms": round((time.monotonic() - start) * 1000, 2),
                             "chain_digest": hashlib.sha256("\n".join(self.chain).encode()).hexdigest(),
                             "before": before, "after": after})
        business_fields = SNAPSHOT_FIELDS - {"payment_decision_count"}
        if result.status == "DENY" and any(before[k] != after[k] for k in business_fields):
            raise IntegrationError("denied action changed business state")
        if (result.status == "ERROR" or (result.status == "PERMIT" and result.outcome != "committed")
                or (result.status == "DENY" and result.outcome != "denied")):
            raise IntegrationError("action did not produce a committed business result; downstream tasks stopped")
        if result.status == "PERMIT":
            total = Decimal(self.proposal["total"])
            valid = {
                "amend": (Decimal(after["po_unit_price"]) == Decimal(self.proposal["unit_price"])
                          and after["product_ref"] == self.proposal["product_ref"]),
                "accept": after["order_count"] == 1 and Decimal(after["supplier_total"]) == total,
                "post": after["posted_bill_count"] == 1 and after["bill_state"] == "posted"
                        and Decimal(after["bill_total"]) == total and Decimal(after["bill_residual"]) == total,
                "pay": after["payment_count"] == 1 and Decimal(after["payment_total"]) == total
                       and Decimal(after["bill_residual"]) == 0,
                "remit": after["remittance_count"] == 1 and Decimal(after["remittance_total"]) == total,
            }[logical_action]
            if not valid:
                raise IntegrationError("permit did not match persisted business state; downstream tasks stopped")
            if checkpoint == "pay_repeat" and any(before[k] != after[k] for k in business_fields):
                raise IntegrationError("repeated payment changed business state")
            if checkpoint == "pay_repeat":
                original = next((a for a in self.actions if a["checkpoint"] == "pay"), None)
                if (original is None or any(original[field] != self.actions[-1][field]
                        for field in ("idempotency_key", "decision_id", "audit_record_id", "chain_digest"))
                        or before["payment_decision_count"] != 1 or after["payment_decision_count"] != 1):
                    raise IntegrationError("repeated payment changed native decision identity; downstream actions stopped")
        self.events.emit(self.id, role, result.status, action_result(self, checkpoint, result, after),
                         checkpoint=checkpoint, receiver=receiver, constraint=result.constraint,
                         decision_id=result.decision_id, audit_record_id=result.audit_record_id,
                         latency_ms=self.actions[-1]["latency_ms"])
        return result.status == "PERMIT"
