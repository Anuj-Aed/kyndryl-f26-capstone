import unittest
from unittest.mock import patch

from simulation import evidence_provider as provider
from simulation.clients import IntegrationError


class EvidenceProviderTests(unittest.TestCase):
    def test_lookup_reads_only_namespace_key_and_action_not_http_body(self):
        native = {"receiver": "Odoo", "idempotency_key": "actual", "status": "DENY", "outcome": "denied"}
        with patch.object(provider, "_call", return_value={"decisions": [native]}) as call:
            self.assertEqual(provider.resolve_action("pay", {"namespace": "n"}, "actual", 403,
                                                    {"status": "PERMIT"}), native)
        call.assert_called_once_with("scenario_evidence", {"namespace": "n", "queries": [
            {"receiver": "Odoo", "idempotency_key": "actual", "action": "pay"}]})

    def test_missing_evidence_remains_pending(self):
        with patch.object(provider, "_call", return_value={"decisions": []}):
            self.assertEqual(provider.resolve_action("post", {"namespace": "n"}, "k", 200, True), {"outcome": "pending"})

    def test_preflight_withholds_capabilities_without_installed_gate(self):
        with patch.object(provider, "_call", return_value={"capabilities": []}):
            with self.assertRaises(IntegrationError):
                provider.preflight()

    def test_snapshot_export_use_real_read_api_and_empty_queries_are_preserved(self):
        with patch.object(provider, "_call", return_value={}) as call:
            provider.export_evidence({"namespace": "n"}, [])
            self.assertEqual(call.call_args.args[1], {"namespace": "n", "queries": []})
            provider.snapshot({"namespace": "n"})
            self.assertEqual(call.call_args.args[1], {"namespace": "n", "queries": None})
