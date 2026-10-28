import uuid
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock, patch

from odoo import SUPERUSER_ID, api
from odoo.addons.portauth_odoo import evidence, ingress
from odoo.service import model as service_model
from odoo.tests import TransactionCase, tagged

from portauth_chain.authorization import AuthorizationResult


@tagged("post_install", "-at_install")
class TestEvidenceLifecycle(TransactionCase):
    def setUp(self):
        super().setUp()
        self.prefix = f"w7:{self._testMethodName}:{uuid.uuid4().hex}:"
        self.headers = lambda key: ingress.PortAuthHeaders(
            ("header.eyJpc3MiOiJpc3N1ZXI6Y2FsZHdlbGwiLCJwZXJtaXNzaW9ucyI6WyJ3cml0ZSJdfQ.signature",),
            "encoded-chain",
            self.prefix + key,
        )

    def tearDown(self):
        def cleanup(cr):
            cr.execute("DELETE FROM portauth_decision WHERE idempotency_key LIKE %s", [self.prefix + "%"])

        evidence._own_cursor(self.env.registry, cleanup)
        super().tearDown()

    def run_action(self, key, *, result=None, finish="commit", context=None, verifier=None):
        cr = self.env.registry.cursor()
        env = api.Environment(cr, SUPERUSER_ID, {})
        try:
            authorization = evidence.authorize_once(
                env,
                headers=self.headers(key),
                presenter_id="agent:buyer-procurement",
                operation="purchase_order:write_line",
                resource="/purchase-orders/PO-1/lines/1",
                context=context or {"amount": 52.45},
                authorize_call=verifier or (lambda: result or AuthorizationResult(True, "audit-1")),
            )
            if finish == "commit":
                cr.commit()
            elif finish == "rollback":
                cr.rollback()
            return authorization
        finally:
            cr.close()

    def decision(self, key):
        with self.env.registry.cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, {})
            decision = env["portauth.decision"].search(
                [("idempotency_key", "=", self.prefix + key)], limit=1
            )
            if not decision:
                return None
            return {
                "verdict": decision.verdict,
                "final_outcome": decision.final_outcome,
                "engine_audit_id": decision.engine_audit_id,
                "attempts": decision.attempt_ids.sorted("attempt_number").mapped("outcome"),
            }

    def decision_count(self, key):
        with self.env.registry.cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, {})
            return env["portauth.decision"].search_count([
                ("idempotency_key", "=", self.prefix + key)
            ])

    def test_models_install_with_documented_native_fields(self):
        expected = {
            "portauth.decision": {
                "name", "idempotency_key", "presenter_id", "operation", "resource",
                "request_fingerprint", "chain_json", "issuers_json", "permissions_json",
                "context_json", "verdict", "failing_constraint", "engine_audit_id",
                "engine_response_json", "final_outcome", "business_result_json", "attempt_ids",
            },
            "portauth.attempt": {
                "decision_id", "request_id", "attempt_number", "outcome",
                "started_at", "finished_at", "detail",
            },
            "portauth.trusted_issuer": {"name", "issuer_id", "jwks_uri", "public_key_json", "active"},
        }
        for model, fields in expected.items():
            with self.subTest(model=model):
                self.assertLessEqual(fields, set(self.env[model]._fields))

    def test_forced_business_rollback_keeps_decision_and_marks_attempt(self):
        self.run_action("rollback", finish="rollback")
        decision = self.decision("rollback")
        self.assertIsNotNone(decision)
        self.assertEqual(decision["verdict"], "permit")
        self.assertEqual(decision["final_outcome"], "rolled_back")
        self.assertEqual(decision["engine_audit_id"], "audit-1")
        self.assertEqual(decision["attempts"], ["rolled_back"])

    def test_commit_callback_finishes_attempt_in_same_request(self):
        self.run_action("commit")
        decision = self.decision("commit")
        self.assertEqual(decision["final_outcome"], "committed")
        self.assertEqual(decision["attempts"], ["committed"])

    def test_forced_serialization_retry_reuses_decision_and_adds_attempt(self):
        verifier = Mock(return_value=AuthorizationResult(True, "audit-retry"))
        cr = self.env.registry.cursor()
        env = api.Environment(cr, SUPERUSER_ID, {})
        calls = 0

        def action():
            nonlocal calls
            calls += 1
            result = evidence.authorize_once(
                env,
                headers=self.headers("retry"),
                presenter_id="agent:buyer-procurement",
                operation="purchase_order:write_line",
                resource="/purchase-orders/PO-1/lines/1",
                context={"amount": 52.45},
                authorize_call=verifier,
            )
            if calls == 1:
                env.cr.execute("DO $$ BEGIN RAISE EXCEPTION 'forced retry' USING ERRCODE = '40001'; END $$")
            return result

        try:
            with patch.object(service_model.time, "sleep"):
                service_model.retrying(action, env)
        finally:
            cr.close()

        decision = self.decision("retry")
        self.assertEqual(calls, 2)
        self.assertEqual(verifier.call_count, 1)
        self.assertEqual(decision["final_outcome"], "committed")
        self.assertEqual(decision["attempts"], ["rolled_back", "committed"])

    def test_committed_repeat_replays_without_second_authorization(self):
        verifier = Mock(return_value=AuthorizationResult(True, "audit-repeat"))
        first = self.run_action("repeat", verifier=verifier)
        evidence.remember_business_result(self.env.registry, first, {"payment_id": 42})
        repeated = self.run_action("repeat", verifier=verifier)
        self.assertTrue(repeated.replayed)
        self.assertEqual(repeated.business_result, {"payment_id": 42})
        self.assertEqual(verifier.call_count, 1)
        decision = self.decision("repeat")
        self.assertEqual(decision["attempts"], ["committed", "replayed"])

    def test_same_key_with_changed_payload_fails_closed(self):
        self.run_action("changed")
        result = self.run_action("changed", context={"amount": 99})
        self.assertFalse(result.allowed)
        self.assertEqual(result.error, "idempotency_key_reused")
        self.assertEqual(self.decision_count("changed"), 1)

    def test_authenticated_presenter_gets_native_local_and_engine_ids(self):
        self.run_action("lookup", result=AuthorizationResult(True, "engine-audit-lookup"))
        registry = self.env.registry
        user_id = None
        try:
            with registry.cursor() as cr:
                env = api.Environment(cr, SUPERUSER_ID, {})
                user = env["res.users"].create({
                    "name": "Evidence lookup agent",
                    "login": f"evidence-{uuid.uuid4().hex}",
                    "portauth_agent_id": "agent:buyer-procurement",
                    "group_ids": [(6, 0, [
                        env.ref("base.group_user").id,
                        env.ref("portauth_odoo.group_portauth_agent").id,
                    ])],
                })
                user_id = user.id
                cr.commit()
            with registry.cursor() as cr:
                env = api.Environment(cr, user_id, {})
                native = env["portauth.decision"].lookup_native(self.prefix + "lookup")
                self.assertEqual(native["status"], "PERMIT")
                self.assertEqual(native["audit_record_id"], "engine-audit-lookup")
                self.assertNotEqual(native["decision_id"], native["audit_record_id"])
                self.assertEqual(native["outcome"], "committed")
                self.assertEqual(native["attempts"], [{"number": 1, "outcome": "committed"}])
        finally:
            if user_id:
                with registry.cursor() as cr:
                    env = api.Environment(cr, SUPERUSER_ID, {})
                    env["res.users"].browse(user_id).unlink()
                    cr.commit()

    def test_ten_concurrent_request_claims_create_exactly_one_decision(self):
        registry = self.env.registry

        def worker(_):
            chain = self.headers("concurrent").chain
            context = {"amount": 52.45}
            fingerprint = evidence._fingerprint(
                "agent:buyer-procurement", "purchase_order:write_line",
                "/purchase-orders/PO-1/lines/1", context, chain,
            )
            return evidence._claim(
                registry,
                key=self.prefix + "concurrent",
                presenter_id="agent:buyer-procurement",
                operation="purchase_order:write_line",
                resource="/purchase-orders/PO-1/lines/1",
                context=context,
                chain=chain,
                fingerprint=fingerprint,
            )

        with ThreadPoolExecutor(max_workers=10) as pool:
            results = list(pool.map(worker, range(10), timeout=10))

        self.assertEqual(sum(inserted for _, inserted in results), 1)
        self.assertEqual(self.decision_count("concurrent"), 1)
