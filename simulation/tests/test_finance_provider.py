import copy
import os
import unittest
from unittest.mock import patch

from portauth_chain import profiles
from simulation import finance_provider, seed
from simulation.clients import IntegrationError, REQUIRED_CAPABILITIES
from simulation.finance_provider import (
    BINDING_FIELDS,
    FINANCE_CAPABILITIES,
    PREPARE_TIMEOUT,
    REQUEST_FIELDS,
    STATE_FIELDS,
)
from simulation.task import validate_snapshot
from simulation.tests.provider_support import Providers, request_for
from simulation.wbs_bridge import FINANCE_FIELDS, WBSBridge

KEY = "admin-key-xyz"
ENVIRONMENT = {"PORTAUTH_FINANCE_ADMIN_KEY": KEY, "PORTAUTH_ODOO_URL": "http://odoo.test:8069/",
               "PORTAUTH_ODOO_DATABASE": "portauth_unit", "PORTAUTH_AGENT_SERVICES_REQUIRED": ""}
VERSIONS = {"odoo": "19.0-test", "portauth_odoo": "19.0.1.3.0"}


class FakeOdoo:
    """Stands in for the admin JSON-2 endpoint and records every request."""

    def __init__(self, test):
        self.calls = []
        self.responses = {}
        self.providers = Providers()
        patcher = patch.object(finance_provider, "http_json", self)
        patcher.start()
        test.addCleanup(patcher.stop)

    def __call__(self, url, body=None, headers=None, timeout=10, opener=None):
        self.calls.append((url, copy.deepcopy(body), dict(headers or {}), timeout))
        response = self.responses[url.rsplit("/", 1)[1]]
        return response(body) if callable(response) else response


class ProviderTests(unittest.TestCase):
    def setUp(self):
        environ = patch.dict("os.environ", ENVIRONMENT)
        environ.start()
        self.addCleanup(environ.stop)
        self.odoo = FakeOdoo(self)
        self.request = request_for("S01")
        self.odoo.responses["finance_preflight"] = (200, {
            "capabilities": sorted(FINANCE_CAPABILITIES), "audience": profiles.BUYER_AUDIENCE,
            "versions": dict(VERSIONS)})

        def prepare(body):
            binding = self.odoo.providers.service.prepare(body["request"])
            return 200, {field: binding[field] for field in BINDING_FIELDS}

        def state(body):
            snapshot = self.odoo.providers.service.snapshot({"namespace": body["namespace"]})
            return 200, {field: snapshot[field] for field in STATE_FIELDS}

        self.odoo.responses["prepare_scenario"] = prepare
        self.odoo.responses["scenario_state"] = state

    def test_field_sets_match_the_bridge_and_server_contract(self):
        self.assertEqual(len(REQUEST_FIELDS), 9)
        self.assertEqual(len(BINDING_FIELDS), 10)
        self.assertEqual(set(STATE_FIELDS), FINANCE_FIELDS)
        self.assertEqual(FINANCE_CAPABILITIES, {"isolated_seed", "bill_guard", "payment_guard",
                                                "state_snapshot", "idempotent_payment"})

    def test_missing_admin_key_fails_before_any_request(self):
        for environment in ({"PORTAUTH_FINANCE_ADMIN_KEY": ""}, {"PORTAUTH_FINANCE_ADMIN_KEY": None}):
            with patch.dict("os.environ", {k: v for k, v in environment.items() if v is not None}):
                if environment["PORTAUTH_FINANCE_ADMIN_KEY"] is None:
                    del os.environ["PORTAUTH_FINANCE_ADMIN_KEY"]
                for call in (finance_provider.preflight, lambda: finance_provider.prepare(self.request),
                             lambda: finance_provider.snapshot({"namespace": "x"})):
                    with self.assertRaisesRegex(
                            IntegrationError,
                            r"Configure PORTAUTH_FINANCE_ADMIN_KEY; see docs/odoo-finance\.md\. "
                            r"No company records were created\."):
                        call()
        self.assertEqual(self.odoo.calls, [])

    def test_preflight_reports_only_server_verified_capabilities(self):
        verified = [c for c in sorted(FINANCE_CAPABILITIES) if c != "idempotent_payment"]
        self.odoo.responses["finance_preflight"] = (200, {
            "capabilities": verified + ["unknown_extra"], "audience": profiles.BUYER_AUDIENCE,
            "versions": dict(VERSIONS)})
        self.assertEqual(finance_provider.preflight(), {
            "capabilities": verified, "audience": profiles.BUYER_AUDIENCE, "versions": VERSIONS})
        provider = self.odoo.providers
        with self.assertRaisesRegex(IntegrationError, "finance preflight did not verify"):
            WBSBridge(finance_provider, provider.evidence, provider.vendor).preflight()

    def test_preflight_composes_when_all_verified(self):
        provider = self.odoo.providers
        bridge = WBSBridge(finance_provider, provider.evidence, provider.vendor)
        self.assertEqual(bridge.preflight()["capabilities"], sorted(REQUIRED_CAPABILITIES))
        url, body, headers, timeout = self.odoo.calls[0]
        self.assertEqual(url, "http://odoo.test:8069/json/2/portauth.finance.scenario/finance_preflight")
        self.assertEqual((body, timeout), ({}, 10))
        self.assertEqual(headers["Authorization"], "Bearer " + KEY)
        self.assertEqual(headers["X-Odoo-Database"], "portauth_unit")

    def test_url_and_database_defaults(self):
        with patch.dict("os.environ"):
            os.environ.pop("PORTAUTH_ODOO_URL")
            os.environ.pop("PORTAUTH_ODOO_DATABASE")
            finance_provider.preflight()
        url, _, headers, _ = self.odoo.calls[-1]
        self.assertEqual(url, "http://127.0.0.1:8069/json/2/portauth.finance.scenario/finance_preflight")
        self.assertEqual(headers["X-Odoo-Database"], "portauth_test")

    def test_bill_profile_self_check(self):
        original = profiles.d2_claims

        def legacy(d1, now):
            return original(d1, now)

        with patch.object(profiles, "d2_claims", legacy):
            with self.assertRaisesRegex(IntegrationError, "bill"):
                finance_provider.preflight()
        self.assertEqual(self.odoo.calls, [])

    def test_bill_profile_self_check_requires_exactly_one_exact_constraint(self):
        original = profiles.d2_claims

        def doubled(d1, now, *, bill_id=None):
            claims = original(d1, now, bill_id=bill_id)
            claims["constraints"].append(copy.deepcopy(claims["constraints"][-1]))
            return claims

        def ignored(d1, now, *, bill_id=None):
            return original(d1, now)

        for replacement in (doubled, ignored):
            with self.subTest(replacement=replacement.__name__), patch.object(profiles, "d2_claims", replacement):
                with self.assertRaises(IntegrationError):
                    finance_provider.preflight()
        self.assertEqual(self.odoo.calls, [])

    def test_bill_profile_self_check_requires_d3_to_keep_the_constraint(self):
        original = profiles.d3_claims

        def dropping(d2, now):
            claims = original(d2, now)
            claims["constraints"] = [c for c in claims["constraints"] if c.get("field") != "billId"]
            return claims

        with patch.object(profiles, "d3_claims", dropping):
            with self.assertRaises(IntegrationError):
                finance_provider.preflight()
        self.assertEqual(self.odoo.calls, [])

    def test_preflight_rejects_malformed_server_response(self):
        for response in ({"capabilities": "isolated_seed", "audience": "a", "versions": {}},
                         {"capabilities": [], "audience": "a"},
                         {"capabilities": [], "audience": "a", "versions": {}, "extra": 1},
                         ["not", "an", "object"]):
            self.odoo.responses["finance_preflight"] = (200, response)
            with self.subTest(response=response), self.assertRaises(IntegrationError):
                finance_provider.preflight()

    def test_prepare_sends_exact_request_and_returns_buyer_binding(self):
        result = finance_provider.prepare(self.request)
        url, body, headers, timeout = self.odoo.calls[-1]
        self.assertTrue(url.endswith("/json/2/portauth.finance.scenario/prepare_scenario"))
        self.assertEqual(body, {"request": request_for("S01")})
        self.assertEqual(headers["Authorization"], "Bearer " + KEY)
        self.assertEqual(headers["X-Odoo-Database"], "portauth_unit")
        self.assertEqual(timeout, PREPARE_TIMEOUT)
        self.assertNotIn("expectations", repr(body))
        self.assertEqual(set(result), set(BINDING_FIELDS))
        seed.validate_buyer_binding(result, self.request)

    def test_isolated_prepare_never_returns_role_api_keys(self):
        full = self.odoo.providers.service.prepare(self.request)
        public = {field: full[field] for field in BINDING_FIELDS if field != "api_keys"}
        self.odoo.responses["prepare_isolated_scenario"] = (200, public)
        with patch.dict(os.environ, {**ENVIRONMENT, "PORTAUTH_AGENT_SERVICES_REQUIRED": "1"}):
            result = finance_provider.prepare(self.request)
        url, _, _, _ = self.odoo.calls[-1]
        self.assertTrue(url.endswith("/json/2/portauth.finance.scenario/prepare_isolated_scenario"))
        self.assertNotIn("api_keys", result)
        self.assertEqual(result["agent_services"], "isolated")
        seed.validate_buyer_binding(result, self.request)

    def test_prepare_rejects_extra_request_keys_and_bad_responses(self):
        with self.assertRaises(IntegrationError):
            finance_provider.prepare({**self.request, "expectations": {"posted_bill_count": 1}})
        with self.assertRaises(IntegrationError):
            finance_provider.prepare({k: v for k, v in self.request.items() if k != "policy"})
        with self.assertRaises(IntegrationError):
            finance_provider.prepare(["not", "a", "request"])
        self.assertEqual(self.odoo.calls, [])

        good = self.odoo.responses["prepare_scenario"]({"request": self.request})[1]
        for response in ({**good, "root": "jwt"}, {**good, "unknown_root": "jwt"},
                         {k: v for k, v in good.items() if k != "api_keys"}, "not an object"):
            self.odoo.responses["prepare_scenario"] = (200, response)
            with self.subTest(response=response), self.assertRaises(IntegrationError):
                finance_provider.prepare(self.request)

    def test_prepare_composes_through_the_bridge(self):
        provider = self.odoo.providers
        bridge = WBSBridge(finance_provider, provider.evidence, provider.vendor)
        bridge.preflight()
        binding = bridge.prepare(self.request)
        self.assertTrue(binding["root"])
        self.assertEqual(binding["namespace"], self.request["namespace"])
        self.assertEqual(binding["po_ref"], self.request["namespace"])

    def test_snapshot_feeds_validate_snapshot(self):
        finance_provider.prepare(self.request)
        state = finance_provider.snapshot({"namespace": self.request["namespace"]})
        url, body, _, _ = self.odoo.calls[-1]
        self.assertTrue(url.endswith("/json/2/portauth.finance.scenario/scenario_state"))
        self.assertEqual(body, {"namespace": self.request["namespace"]})
        self.assertEqual(set(state), set(STATE_FIELDS))
        validate_snapshot({**state, "order_count": 0, "remittance_count": 0, "supplier_total": "0.00",
                           "remittance_total": "0.00", "payment_decision_count": 0})

    def test_snapshot_rejects_wrong_key_sets(self):
        good = {"posted_bill_count": 0, "payment_count": 0, "po_unit_price": "50.00",
                "product_ref": "KEYBOARD-STANDARD", "bill_total": "5245.00", "bill_state": "draft",
                "bill_residual": "5245.00", "payment_total": "0.00"}
        for response in ({**good, "extra": 1}, {k: v for k, v in good.items() if k != "bill_state"}, "x"):
            self.odoo.responses["scenario_state"] = (200, response)
            with self.subTest(response=response), self.assertRaises(IntegrationError):
                finance_provider.snapshot({"namespace": "ns"})

    def test_snapshot_needs_a_namespace(self):
        for binding in ({}, {"namespace": ""}, {"namespace": 7}, "ns"):
            with self.subTest(binding=binding), self.assertRaises(IntegrationError):
                finance_provider.snapshot(binding)
        self.assertEqual(self.odoo.calls, [])

    def test_errors_never_leak_secrets(self):
        for method, call in (("finance_preflight", finance_provider.preflight),
                             ("prepare_scenario", lambda: finance_provider.prepare(self.request)),
                             ("scenario_state", lambda: finance_provider.snapshot({"namespace": "ns"}))):
            self.odoo.responses[method] = (500, {"message": "secret-key-123", "debug": KEY})
            with self.subTest(method=method), self.assertRaises(IntegrationError) as caught:
                call()
            text = str(caught.exception)
            self.assertNotIn("secret-key-123", text)
            self.assertNotIn(KEY, text)
            self.assertIn("HTTP 500", text)

    def test_transport_failures_are_bounded(self):
        def explode(*args, **kwargs):
            raise OSError("secret-key-123 connection detail")

        with patch.object(finance_provider, "http_json", explode):
            with self.assertRaises(IntegrationError) as caught:
                finance_provider.preflight()
        self.assertNotIn("secret-key-123", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
