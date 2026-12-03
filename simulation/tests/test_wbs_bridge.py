import copy
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timezone
from unittest.mock import patch
from urllib.error import HTTPError

from portauth_chain.header import decode_chain
from portauth_chain import profiles
from portauth_chain.tokens import decode_unverified, sign
from simulation import wbs_bridge
from simulation.clients import IntegrationError, LiveBackend, REQUIRED_CAPABILITIES
from simulation.run import main
from simulation.tests.provider_support import Providers, install_bill_profile_double, request_for


class BridgeTests(unittest.TestCase):
    def setUp(self):
        install_bill_profile_double(self)
        self.providers = Providers()
        self.sleeps = []
        self.bridge = wbs_bridge.WBSBridge(self.providers.finance, self.providers.evidence,
                                           self.providers.vendor, sleeper=self.sleeps.append)
        self.bridge.preflight()
        self.request = request_for()
        self.binding = self.bridge.prepare(self.request)

    def native(self, action="amend", key="native-key"):
        now = datetime.now(timezone.utc)
        claims = profiles.d1_claims(decode_unverified(self.binding["root"]), now,
                                    product_id=self.binding["substitute_product_id"])
        chain = [self.binding["root"], sign(claims, self.providers.service.keys["coordinator"])]
        if action in {"post", "pay", "remit"}:
            claims = profiles.d2_claims(claims, now, bill_id=str(self.binding["bill_id"]))
            chain.append(sign(claims, self.providers.service.keys["procurement"]))
        if action in {"pay", "remit"}:
            claims = profiles.d3_claims(claims, now)
            chain.append(sign(claims, self.providers.service.keys["ap"]))
        return self.providers.service.perform(action, self.binding, self.request["offer"],
                                               chain, key)

    def test_native_replay_attempt_preserves_the_committed_logical_outcome(self):
        record = {"receiver": "Odoo", "idempotency_key": "repeat", "status": "PERMIT", "constraint": "",
                  "decision_id": "local-real", "audit_record_id": "engine-real", "outcome": "committed",
                  "attempts": [{"outcome": "committed"}, {"outcome": "replayed"}]}
        self.assertEqual(wbs_bridge._result(record, "Odoo", "repeat")["outcome"], "committed")
        with self.assertRaises(IntegrationError):
            wbs_bridge._result({**record, "attempts": [{"outcome": "replayed"}]}, "Odoo", "repeat")
        for status, outcome in (("DENY", "denied"), ("PERMIT", "rolled_back")):
            with self.assertRaises(IntegrationError):
                wbs_bridge._result({**record, "status": status, "outcome": outcome}, "Odoo", "repeat")

    def test_preflight_calls_all_owners_and_aggregates_checked_metadata(self):
        self.assertEqual(set(self.bridge.metadata["capabilities"]), REQUIRED_CAPABILITIES)
        self.assertEqual(self.bridge.metadata["audiences"], ["http://portauth-engine:3200", "brenner"])
        self.assertEqual([c[:2] for c in self.providers.calls[:3]],
                         [(owner, "preflight") for owner in ("finance", "evidence", "vendor")])

    def test_missing_capability_fails_and_invalidates_previous_preflight(self):
        self.providers.finance.preflight = lambda: {"capabilities": [], "audience": "odoo", "versions": {"odoo": "x"}}
        with self.assertRaisesRegex(IntegrationError, "finance preflight"):
            self.bridge.preflight()
        with self.assertRaisesRegex(IntegrationError, "successful preflight"):
            self.bridge.prepare(self.request)

    def test_missing_helper_fails_before_any_setup(self):
        self.providers.vendor.vendor_request = None
        with self.assertRaisesRegex(IntegrationError, "missing required helpers"):
            self.bridge.preflight()

    def test_missing_finance_bill_profile_fails_before_setup(self):
        with patch("portauth_chain.profiles.d2_claims", lambda parent, now: {}):
            with self.assertRaisesRegex(IntegrationError, "d2_claims must accept bill_id"):
                self.bridge.preflight()

    def test_audience_and_version_mismatches_fail(self):
        original = self.providers.evidence.preflight
        for changes in ({"audience": "wrong"}, {"versions": {"odoo": "conflicting"}}, {"versions": {}}):
            with self.subTest(changes=changes):
                self.providers.evidence.preflight = lambda: {**original(), **changes}
                with self.assertRaises(IntegrationError):
                    self.bridge.preflight()

    def test_prepare_orders_helpers_and_never_gives_vendor_runtime_keys(self):
        calls = [c for c in self.providers.calls if c[1] == "prepare"]
        self.assertEqual([c[0] for c in calls], ["finance", "vendor"])
        buyer = calls[-1][3]
        self.assertNotIn("api_keys", buyer)
        self.assertEqual(buyer["bill_id"], self.binding["bill_id"])
        self.assertNotIn("expectations", calls[0][2])
        self.assertEqual(self.binding["supplier_offer_ref"], "bridge-test-offer")

    def test_bad_buyer_binding_stops_before_vendor_setup(self):
        self.providers.calls.clear()
        self.providers.finance.prepare = lambda request: {"namespace": request["namespace"], "po_id": False}
        with self.assertRaises(IntegrationError):
            self.bridge.prepare(self.request)
        self.assertFalse(any(c[:2] == ("vendor", "prepare") for c in self.providers.calls))

    def test_vendor_cannot_overwrite_buyer_binding(self):
        self.providers.vendor.prepare = lambda *args: {"namespace": self.request["namespace"], "bill_id": 999}
        with self.assertRaisesRegex(IntegrationError, "cannot replace"):
            self.bridge.prepare(self.request)

    def test_expectations_are_never_passed_to_providers(self):
        with self.assertRaisesRegex(IntegrationError, "actor inputs"):
            self.bridge.prepare({**self.request, "expectations": []})

    def test_setup_must_return_unknown_root_for_negative_probe(self):
        original = self.providers.vendor.prepare
        self.providers.vendor.prepare = lambda *args: {k: v for k, v in original(*args).items() if k != "unknown_root"}
        with self.assertRaisesRegex(IntegrationError, "unknown-issuer root"):
            self.bridge.prepare(request_for("S03", "unknown-root-test"))

    def test_snapshot_reads_all_owners_without_predicting_state(self):
        state = self.providers.service.states[self.binding["namespace"]]
        state.update(po_unit_price="51.23", bill_residual="12.34", payment_decision_count=7, order_count=2)
        self.assertEqual(self.bridge.snapshot(self.binding), state)
        self.providers.finance.snapshot = lambda binding: {"payment_count": 0}
        with self.assertRaisesRegex(IntegrationError, "missing required fields"):
            self.bridge.snapshot(self.binding)

    def test_snapshot_rejects_invalid_native_numbers(self):
        state = self.providers.service.states[self.binding["namespace"]]
        for field, value in (("payment_count", True), ("bill_residual", "NaN"), ("payment_total", 0.0)):
            old = state[field]
            state[field] = value
            with self.subTest(field=field), self.assertRaises(IntegrationError):
                self.bridge.snapshot(self.binding)
            state[field] = old

    def test_vendor_mapper_can_probe_after_buyer_denial(self):
        proposal = {**self.request["offer"], "unit_price": "53.90"}
        chain = ["original-chain"]
        mapped = self.bridge.vendor_request("accept", self.binding, proposal, chain)
        self.assertEqual(mapped["proposal"]["unit_price"], "53.90")
        self.assertEqual(mapped["credentials"], chain)
        self.assertEqual(self.bridge.snapshot(self.binding)["order_count"], 0)

    def test_vendor_remittance_mapper_requires_observed_payment(self):
        with self.assertRaisesRegex(IntegrationError, "vendor vendor_request failed"):
            self.bridge.vendor_request("remit", self.binding, self.request["offer"], [self.binding["root"]])

    def test_provider_cannot_mutate_outgoing_header_chain(self):
        chain = ["original-chain"]
        def mapper(action, binding, proposal, received):
            received.append("changed")
            binding["bill_id"] = 999
            return {"mapped": True}
        self.providers.vendor.vendor_request = mapper
        original = copy.deepcopy(self.binding)
        self.bridge.vendor_request("accept", self.binding, self.request["offer"], chain)
        self.assertEqual(chain, ["original-chain"])
        self.assertEqual(self.binding, original)

    def test_native_lookup_keeps_local_and_engine_ids_separate(self):
        result = self.native()
        resolved = self.bridge.resolve_action("amend", self.binding, "native-key", 200, True)
        self.assertEqual(resolved, result.__dict__)
        self.assertNotEqual(resolved["decision_id"], resolved["audit_record_id"])

    def test_bounded_read_retry_observes_commit_without_mutating(self):
        result = self.native()
        record = copy.deepcopy(self.providers.service.decisions[self.binding["namespace"]]["native-key"])
        reads = [{}, {"outcome": "pending"}, record]
        self.providers.evidence.resolve_action = lambda *args: reads.pop(0)
        self.assertEqual(self.bridge.resolve_action("amend", self.binding, "native-key", 200, True), result.__dict__)
        self.assertEqual(self.sleeps, [0.2, 0.2])
        self.assertEqual(len(self.providers.service.calls), 1)

    def test_uncertain_commit_stops_after_five_reads(self):
        self.providers.evidence.resolve_action = lambda *args: {"outcome": "unknown"}
        with self.assertRaisesRegex(IntegrationError, "uncertain"):
            self.bridge.resolve_action("pay", self.binding, "missing-key", 200, {})
        self.assertEqual(len(self.sleeps), 4)
        self.assertEqual(self.providers.service.calls, [])

    def test_bad_evidence_is_never_inferred_from_success_body(self):
        self.native()
        record = self.providers.service.decisions[self.binding["namespace"]]["native-key"]
        for changes in ({"decision_id": ""}, {"attempts": []}, {"receiver": "Brenner"},
                        {"idempotency_key": "wrong-key"}, {"attempts": [{"outcome": "rolled_back"}]}):
            with self.subTest(changes=changes):
                self.providers.evidence.resolve_action = lambda *args: {**record, **changes}
                with self.assertRaises(IntegrationError):
                    self.bridge.resolve_action("amend", self.binding, "native-key", 200, {"allowed": True})

    def test_outage_is_not_relabelled_unknown_issuer(self):
        def failed(*args):
            raise IntegrationError("JWKS unavailable Bearer SECRET eyJ.private.jwt")
        self.providers.vendor.resolve_action = failed
        with self.assertRaises(IntegrationError) as raised:
            self.bridge.resolve_action("accept", self.binding, "key", 403, {})
        self.assertNotIn("SECRET", str(raised.exception))
        self.assertNotIn("untrusted_issuer", str(raised.exception))

    def test_http_error_and_native_disagreement_fail(self):
        self.native()
        for status in (403, 500):
            with self.subTest(status=status), self.assertRaises(IntegrationError):
                self.bridge.resolve_action("amend", self.binding, "native-key", status, {})

    def test_export_reads_independently_preserves_originals_and_deduplicates_repeat(self):
        result = self.native("pay", "payment-key")
        action = {"receiver": "Odoo", "idempotency_key": "payment-key", "checkpoint": "pay",
                  "status": "INVENTED", "decision_id": "invented"}
        exported = self.bridge.export_evidence(self.binding, [action, {**action, "checkpoint": "pay_repeat"}])
        self.assertEqual(len(exported["decisions"]), 1)
        self.assertEqual(exported["decisions"][0]["decision_id"], result.decision_id)
        self.assertIn("chain", exported["native"]["Odoo"]["raw"])
        query = next(c[2] for c in self.providers.calls if c[:2] == ("evidence", "export_evidence"))
        self.assertEqual(query, [{"receiver": "Odoo", "idempotency_key": "payment-key", "action": "pay"}])

    def test_export_rejects_missing_duplicate_and_cross_receiver_decisions(self):
        self.native()
        action = {"receiver": "Odoo", "idempotency_key": "native-key", "checkpoint": "amend"}
        record = self.providers.service.decisions[self.binding["namespace"]]["native-key"]
        for records in ([], [record, record], [{**record, "receiver": "Brenner"}]):
            with self.subTest(records=records):
                self.providers.evidence.export_evidence = lambda *args: {"decisions": records}
                with self.assertRaises(IntegrationError):
                    self.bridge.export_evidence(self.binding, [action])

    def test_all_six_module_entry_points_use_configured_composition(self):
        self.native()
        with patch.object(wbs_bridge, "_configured", return_value=self.bridge):
            self.assertEqual(wbs_bridge.preflight(), self.bridge.metadata)
            fresh = wbs_bridge.prepare(request_for(namespace="module-test"))
            self.assertEqual(wbs_bridge.snapshot(fresh)["payment_count"], 0)
            self.assertIn("credentials", wbs_bridge.vendor_request("accept", fresh, self.request["offer"], [fresh["root"]]))
            self.assertEqual(wbs_bridge.resolve_action("amend", self.binding, "native-key", 200, True)["status"], "PERMIT")
            self.assertEqual(wbs_bridge.export_evidence(fresh, [])["decisions"], [])

    def test_missing_provider_configuration_has_no_runtime_double_fallback(self):
        with patch.dict(os.environ, {}, clear=True), self.assertRaisesRegex(IntegrationError, "FINANCE_PROVIDER"):
            wbs_bridge.preflight()

    def test_configured_module_imports_all_three_providers_once(self):
        settings = {f"PORTAUTH_SIMULATION_{owner.upper()}_PROVIDER": f"test_{owner}_helpers"
                    for owner in wbs_bridge.PROVIDERS}
        wbs_bridge._load.cache_clear()
        self.addCleanup(wbs_bridge._load.cache_clear)
        with patch.dict(os.environ, settings, clear=True), patch.object(wbs_bridge.importlib, "import_module",
                side_effect=[self.providers.finance, self.providers.evidence, self.providers.vendor]) as imported:
            metadata = wbs_bridge.preflight()
            binding = wbs_bridge.prepare(request_for(namespace="configured-module"))
            self.assertEqual(wbs_bridge.snapshot(binding)["payment_count"], 0)
            self.assertEqual(metadata["audiences"], self.bridge.metadata["audiences"])
            self.assertEqual([c.args[0] for c in imported.call_args_list], list(settings.values()))

    def test_import_failure_is_safe_and_missing_helpers_are_explicit(self):
        with patch.object(wbs_bridge.importlib, "import_module", side_effect=RuntimeError("SECRET")):
            with self.assertRaisesRegex(IntegrationError, "Cannot import finance provider"):
                wbs_bridge._load("missing.finance", "missing.evidence", "missing.vendor")


class ComposedHTTPTests(unittest.TestCase):
    """Real role/client/bridge code, injected HTTP and provider doubles only."""

    def setUp(self):
        install_bill_profile_double(self)
        self.providers = Providers()
        self.requests, self.wizards = [], {}
        self.bridge = wbs_bridge.WBSBridge(self.providers.finance, self.providers.evidence, self.providers.vendor)
        self.client = LiveBackend(bridge=self.bridge, environ=self.providers.service.environ, opener=self.open)

    def open(self, request, timeout):
        self.requests.append(request)
        body = json.loads(request.data)
        chain = list(decode_chain(request.get_header("X-portauth-chain")))
        key = request.get_header("Idempotency-key")
        if "/json/2/" in request.full_url:
            if request.full_url.endswith("account.payment.register/create"):
                bill = body["context"]["active_id"]
                wizard = 10000 + bill
                self.wizards[wizard] = bill
                return self.response([wizard])
            action = {"write": "amend", "action_post": "post", "action_create_payments": "pay"}[request.full_url.rsplit("/", 1)[-1]]
            field = "line_id" if action == "amend" else "bill_id"
            target = self.wizards[body["ids"][0]] if action == "pay" else body["ids"][0]
            binding = next(b for b in self.providers.service.bindings.values() if b[field] == target)
            role = {"amend": "procurement", "post": "ap", "pay": "payments"}[action]
            self.assertEqual(request.get_header("Authorization"), "Bearer " + binding["api_keys"][role])
            self.assertEqual(request.get_header("X-odoo-database"), binding["database"])
        else:
            action = "accept" if request.full_url.endswith("/order/accept") else "remit"
            binding = self.providers.service.bindings[body["namespace"]]
            self.assertEqual(body["credentials"], chain)
            if action == "remit":
                self.assertEqual(body["payment_ref"], "observed-test-payment")
        proposal = next(r["offer"] for r in self.providers.service.requests if r["namespace"] == binding["namespace"])
        result = self.providers.service.perform(action, binding, proposal, chain, key)
        if result.status == "DENY":
            raise HTTPError(request.full_url, 403, "Forbidden", {}, io.BytesIO(b'{"error":"native denial"}'))
        return self.response(True)

    @staticmethod
    def response(body):
        response = io.BytesIO(json.dumps(body).encode())
        response.status = 200
        return response

    def test_all_eight_scenarios_through_composed_bridge_and_http_envelopes(self):
        with tempfile.TemporaryDirectory() as tmp:
            stream = io.StringIO()
            code = main(["--suite", "full", "--output", tmp, "--run-id", "composed"], backend=self.client,
                        environ=self.providers.service.environ, stream=stream)
            self.assertEqual(code, 0, stream.getvalue())
            self.assertEqual(json.loads((Path(tmp) / "composed/summary.json").read_text())["passed"], 8)
            public = (Path(tmp) / "composed/events.jsonl").read_text()
            self.assertNotIn("private-native-chain", public)
            self.assertNotIn("test-only-payments", public)
        payments = [r for r in self.requests if r.full_url.endswith("/action_create_payments")]
        self.assertEqual(payments[-2].data, payments[-1].data)
        for header in ("Idempotency-key", "X-portauth-chain", "Authorization"):
            self.assertEqual(payments[-2].get_header(header), payments[-1].get_header(header))


if __name__ == "__main__":
    unittest.main()
