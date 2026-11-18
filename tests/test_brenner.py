"""Brenner contracts. Injected verifier results are not live PortAuth verification."""
import concurrent.futures
import json
import tempfile
import unittest
import sqlite3
from pathlib import Path
from unittest.mock import Mock

from brenner.receiver import Receiver, VERIFIER_TIMEOUT
from brenner.state import SupplierAdmin
from brenner.integration import vendor_request, snapshot, resolve_action, export_evidence
from portauth_chain.authorization import AuthorizationResult
from portauth_chain.fixtures import build_valid_chain
from portauth_chain.keys import KEY_NAMES, generate_private_jwk, kid_for
from portauth_chain.profiles import DEMO_CONTEXT
from datetime import datetime, timezone


class BrennerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        signers = {n: generate_private_jwk(kid_for(n)) for n in KEY_NAMES}
        cls.chain = build_valid_chain(signers, DEMO_CONTEXT, datetime.now(timezone.utc))[:2]

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "supplier.db"
        self.admin = SupplierAdmin(self.path)
        self.admin.seed(dict(namespace="run-S01", po_ref="P00001", line_id="1", offer_id="Q-049",
                             original_price="50.00", unit_price="52.45", quantity=100,
                             currency="USD", vendor_ref="V-VENDOR", customer_ref="C-CALDWELL"))
        self.verifier = Mock(return_value=AuthorizationResult(True, "audit-real-response", http_status=200,
                            response={"decision": "allow", "auditRecordId": "audit-real-response"}))
        self.receiver = Receiver(self.path, engine_url="http://brenner-engine:3200", verifier=self.verifier)
        self.binding = dict(namespace="run-S01", po_ref="P00001", line_id=1,
                            brenner_offer_id="Q-049", brenner_payment_ref="PAY-1", brenner_bill_ref="BILL-1")
        self.body = vendor_request("accept", self.binding, {}, self.chain)

    def accept(self, key="k1", body=None, chain=None):
        return self.receiver.handle("/order/accept", body or self.body, chain or self.chain, key)

    def test_allowed_context_is_supplier_owned(self):
        status, result = self.accept()
        self.assertEqual(status, 200)
        self.assertEqual(result["outcome"], "committed")
        self.assertEqual(snapshot(self.path, self.binding)["order_count"], 1)
        sent = self.verifier.call_args.kwargs
        self.assertEqual(sent["engine_url"], "http://brenner-engine:3200")
        self.assertEqual(sent["timeout"], VERIFIER_TIMEOUT)
        self.assertEqual(sent["operation"], "vendor_order:submit")
        self.assertEqual(sent["context"]["amount"], 5245.0)
        self.assertEqual(sent["context"]["priceIncreasePct"], 4.9)
        self.assertEqual(sent["context"]["authorizationContext"]["originalPrice"], 50.0)

    def test_caller_cannot_override_trusted_context(self):
        status, _ = self.accept(body={**self.body, "amount": 1})
        self.assertEqual(status, 403)
        self.verifier.assert_not_called()
        self.assertEqual(snapshot(self.path, self.binding)["order_count"], 0)

    def test_verifier_rejections_never_mutate(self):
        for reason in ("issuer_untrusted", "credential_expired", "signature_invalid", "audience_mismatch",
                       "subject_binding_mismatch", "permission_denied", "delegation_widened", "credential_revoked",
                       "tier1_revocation_unavailable", "verifier_unavailable"):
            with self.subTest(reason=reason):
                self.verifier.return_value = AuthorizationResult(False, error=reason)
                status, body = self.accept(key=reason)
                self.assertIn(status, (403, 503))
                self.assertEqual(body["status"], "ERROR" if status == 503 else "DENY")
                self.assertEqual(snapshot(self.path, self.binding)["order_count"], 0)

    def test_vendor_refusal_uses_native_snake_case_constraint_evidence(self):
        self.verifier.return_value = AuthorizationResult(False, "audit-vendor", error="constraint_failed", response={
            "constraint_results": [{"pass": False, "field": "vendorRef",
                                    "expected": "V-OTHER", "actual": "V-VENDOR"}]})
        status, result = self.receiver.handle("/order/check", self.body, self.chain, "vendor-preview")
        self.assertEqual((status, result["status"], result["constraint"]), (403, "DENY", "vendorRef"))
        self.assertEqual(snapshot(self.path, self.binding)["order_count"], 0)

    def test_direct_brenner_expiry_refusal_is_unchanged_and_named(self):
        self.verifier.return_value = AuthorizationResult(False, "audit-expired", error="credential_expired")
        status, result = self.receiver.handle("/order/check", self.body, self.chain, "expired-preview")
        self.assertEqual((status, result["status"], result["constraint"], result["outcome"]),
                         (403, "DENY", "credential_expired", "denied"))
        self.assertEqual(snapshot(self.path, self.binding)["order_count"], 0)

    def test_stateful_denial_reports_committed_amount(self):
        self.verifier.return_value = AuthorizationResult(False, "audit-cumulative",
            error="stateful_limit_exceeded", response={"statefulConstraintResults": [{
                "type": "CumulativeLimitConstraint", "field": "committedAmount",
                "pass": False, "expected": "<= 5245", "actual": 10490}]})
        status, result = self.receiver.handle("/order/check", self.body, self.chain, "cumulative-preview")
        self.assertEqual((status, result["status"], result["constraint"]),
                         (403, "DENY", "committedAmount"))

    def test_delegated_identity_cannot_be_a_root(self):
        status, _ = self.accept(chain=self.chain[1:])
        self.assertEqual(status, 403)
        self.verifier.assert_called_once()
        self.assertEqual(snapshot(self.path, self.binding)["order_count"], 0)

    def test_unknown_root_is_refused_even_if_verifier_misconfigured(self):
        from portauth_chain.tokens import decode_unverified, sign
        claims = decode_unverified(self.chain[0])
        claims["iss"] = "http://reachable-test-issuer"
        token = sign(claims, generate_private_jwk("second-key"))
        status, body = self.accept(chain=[token, self.chain[1]])
        self.assertEqual((status, body["constraint"]), (403, "untrusted_issuer"))
        self.verifier.assert_called_once()
        self.assertEqual(snapshot(self.path, self.binding)["order_count"], 0)

    def test_direct_store_mutation_without_capability_accepts_zero(self):
        with self.assertRaises(PermissionError):
            self.receiver.store.mutate(None, "run-S01", "accept", self.body)
        self.assertEqual(snapshot(self.path, self.binding)["order_count"], 0)

    def test_duplicates_reverify_and_do_not_duplicate_orders(self):
        first = self.accept()
        self.assertEqual(self.accept(), first)
        self.assertEqual(self.verifier.call_count, 2)
        self.assertEqual(snapshot(self.path, self.binding)["order_count"], 1)
        self.verifier.return_value = AuthorizationResult(False, error="credential_revoked")
        self.assertEqual(self.accept()[0], 403)
        self.assertEqual(snapshot(self.path, self.binding)["order_count"], 1)

    def test_key_conflict_and_namespace_isolation(self):
        self.accept()
        status, _ = self.accept(body={**self.body, "offer_id": "Q-078"})
        self.assertEqual(status, 403)
        self.assertEqual(self.accept(body={**self.body, "namespace": "another-run"})[0], 403)
        self.assertEqual(snapshot(self.path, self.binding)["order_count"], 1)

    def test_concurrent_duplicate_submissions(self):
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as executor:
            results = list(executor.map(lambda _: self.accept(), range(12)))
        self.assertTrue(all(r == results[0] for r in results))
        self.assertEqual(snapshot(self.path, self.binding)["order_count"], 1)

    def test_remittance_requires_observed_payment_and_order(self):
        remit = vendor_request("remit", self.binding, {}, self.chain)
        self.assertEqual(self.receiver.handle("/remittance", remit, self.chain, "r1")[0], 403)
        self.accept()
        self.assertEqual(self.receiver.handle("/remittance", remit, self.chain, "r2")[0], 403)
        self.admin.record_payment("run-S01", "PAY-1", "BILL-1", "5245.00", "USD", "BNK1")
        status, body = self.receiver.handle("/remittance", remit, self.chain, "r3")
        self.assertEqual(status, 200)
        self.assertEqual(snapshot(self.path, self.binding)["remittance_count"], 1)
        sent = self.verifier.call_args.kwargs
        self.assertEqual(sent["operation"], "vendor_remittance:send")
        self.assertEqual(sent["resource"], "/vendor-bills/BILL-1/payments")
        self.assertEqual(sent["context"]["billId"], "BILL-1")

    def test_helpers_return_stored_native_results(self):
        _, response = self.accept()
        actual = resolve_action(self.path, "accept", self.binding, "k1", 200, {})
        self.assertEqual(actual["decision_id"], response["decision_id"])
        exported = export_evidence(self.path, self.binding)
        self.assertEqual(exported["decisions"][0]["audit_record_id"], "audit-real-response")
        self.assertNotIn(self.chain[0], json.dumps(exported))

    def test_invalid_seed_rejected(self):
        with self.assertRaises(ValueError):
            self.admin.seed(dict(namespace="bad"))

    def test_same_po_line_cannot_be_bound_to_another_namespace(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.admin.seed(dict(namespace="another-run", po_ref="P00001", line_id="1", offer_id="Q-049",
                                 original_price="50.00", unit_price="52.45", quantity=100,
                                 currency="USD", vendor_ref="V-VENDOR", customer_ref="C-CALDWELL"))
        self.assertEqual(self.accept(body={**self.body, "namespace": "another-run"})[0], 403)
        self.assertEqual(snapshot(self.path, self.binding)["order_count"], 0)

    def test_action_evidence_cannot_be_relabelled(self):
        self.accept()
        with self.assertRaises(ValueError):
            resolve_action(self.path, "remit", self.binding, "k1", 200, {})

    def test_audience_and_expiry_cannot_be_omitted(self):
        from portauth_chain.tokens import decode_unverified, sign
        for field in ("aud", "exp"):
            claims = decode_unverified(self.chain[0])
            del claims[field]
            token = sign(claims, generate_private_jwk(kid_for("buyer_issuer")))
            status, _ = self.accept(chain=[token, self.chain[1]])
            self.assertEqual(status, 403)
            self.verifier.assert_not_called()
            self.assertEqual(snapshot(self.path, self.binding)["order_count"], 0)

    def test_multi_audience_chain_is_forwarded_without_rewriting(self):
        from portauth_chain.tokens import decode_unverified, sign
        key = generate_private_jwk(kid_for("buyer_issuer"))
        tokens = []
        for token in self.chain:
            claims = decode_unverified(token)
            claims["aud"] = ["http://portauth-engine:3200", "http://brenner-engine:3200"]
            tokens.append(sign(claims, key))
        # Injected verifier: checks transport preservation, NOT live signature acceptance.
        self.assertEqual(self.accept(chain=tokens)[0], 200)
        self.assertEqual(self.verifier.call_args.kwargs["credentials"], tokens)


if __name__ == "__main__":
    unittest.main()
