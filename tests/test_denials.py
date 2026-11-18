import unittest

from portauth_chain.authorization import AuthorizationResult
from portauth_chain.denials import denial_message, failing_constraint
from portauth_chain.fixtures import DENY_FIXTURES


class DenialMessageTests(unittest.TestCase):
    def message(self, **changes):
        args = dict(allowed=False, decision_id="audit-123", error="constraint_failed")
        args.update(changes)
        return denial_message("purchase_order:write_line", AuthorizationResult(**args), secrets=("private-key",))

    def test_bill_binding_failure_names_the_safe_field(self):
        result = AuthorizationResult(False, "audit-bill", error="constraint_violation", response={
            "constraintResults": [{"field": "billId", "pass": False, "expected": "42", "actual": "43"}]})
        self.assertIn("constraint=billId", denial_message("vendor_payment:register", result))

    def test_constraint_failure_includes_audit_field_expected_and_actual(self):
        msg = self.message(response={"constraintResults": [{"type": "NumericLimitConstraint",
            "field": "priceIncreasePct", "pass": False, "expected": "lte 5", "actual": 7.8}]})
        for part in ("audit-123", "constraint=priceIncreasePct", "expected=lte 5", "actual=7.8"):
            self.assertIn(part, msg)

    def test_stateful_failure_is_found_after_passing_ordinary_constraints(self):
        msg = self.message(response={"constraintResults": [{"pass": True}], "statefulResults": [
            {"type": "UsageLimitConstraint", "pass": False, "expected": 2, "actual": 3}]})
        self.assertIn("constraint=UsageLimitConstraint", msg)

    def test_shared_constraint_name_handles_engine_key_variants(self):
        for key in ("constraintResults", "constraint_results", "statefulConstraintResults",
                    "statefulResults", "stateful_results"):
            with self.subTest(key=key):
                result = AuthorizationResult(False, "audit", error="constraint_failed", response={
                    key: [{"type": "CumulativeLimitConstraint", "field": "committedAmount", "pass": False}]})
                self.assertEqual(failing_constraint(result), "committedAmount")

    def test_each_fixture_rejection_category_reports_reason_and_audit(self):
        for fixture in DENY_FIXTURES:
            code = fixture.expected_error
            with self.subTest(fixture=fixture.name):
                msg = self.message(error=code)
                self.assertIn("decision_id=audit-123", msg)
                self.assertIn("reason=" + code, msg)
                self.assertIn("constraint=not_evaluated", msg)

    def test_all_six_constraint_types_produce_useful_diagnostics(self):
        cases = [("NumericLimitConstraint", "amount"), ("TemporalWindowConstraint", "timestamp"),
                 ("EnumeratedListConstraint", "vendorRef"), ("StringPatternConstraint", "authorizationContext.poId"),
                 ("CumulativeLimitConstraint", "amount"), ("UsageLimitConstraint", None)]
        for kind, field in cases:
            with self.subTest(kind=kind):
                key = "statefulResults" if kind in ("CumulativeLimitConstraint", "UsageLimitConstraint") else "constraintResults"
                msg = self.message(response={key: [{"type": kind, "field": field, "pass": False,
                                                    "expected": "allowed", "actual": "blocked"}]})
                self.assertIn("decision_id=audit-123", msg)
                self.assertIn("constraint=" + (field or kind), msg)
                self.assertIn("expected=allowed; actual=blocked", msg)

    def test_outage_does_not_invent_an_audit_id(self):
        self.assertIn("decision_id=unavailable", self.message(decision_id=None, error="verifier_unavailable"))

    def test_unknown_constraint_type_remains_identifiable(self):
        msg = self.message(error="constraint_unknown", response={"constraintResults": [
            {"type": "GeoFenceConstraint", "field": "geo", "pass": False, "error": "constraint_unknown"}]})
        self.assertIn("constraint=GeoFenceConstraint", msg)

    def test_valid_audit_id_is_not_truncated(self):
        audit_id = "a" * 128
        self.assertIn("decision_id=" + audit_id + ";", self.message(decision_id=audit_id))

    def test_malformed_diagnostics_are_safe_and_bounded(self):
        for response in ({"constraintResults": None}, {"statefulResults": [None, []]},
                         {"constraintResults": [{"pass": False, "field": [], "type": [],
                                                 "actual": {"secret": "private-key"}}]}):
            msg = self.message(response=response, message="private-key must never be echoed")
            self.assertLessEqual(len(msg), 512)
            self.assertNotIn("private-key", msg)

    def test_secret_tokens_and_newlines_are_not_echoed(self):
        msg = self.message(response={"constraintResults": [{"pass": False, "field": "vendorRef",
            "actual": "private-key\nheader.payload.signature", "expected": "X" * 1000}]})
        self.assertNotIn("private-key", msg)
        self.assertNotIn("header.payload.signature", msg)
        self.assertNotIn("\n", msg)
        self.assertLessEqual(len(msg), 512)
