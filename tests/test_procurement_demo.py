import io
import json
import unittest
from unittest.mock import patch
from urllib import error

from agents.procurement_demo import (
    PortAuthClient,
    PortAuthError,
    SAMPLE_ORDER,
    propose_substitution,
)


class StubClient:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def evaluate(self, credential, presenter_id, request_context):
        self.calls.append((credential, presenter_id, request_context))
        return self.response


class ProcurementDemoTests(unittest.TestCase):
    def test_explicit_allow_updates_order_after_evaluation(self):
        client = StubClient({"decision": "allow", "auditRecordId": "audit-123"})

        result = propose_substitution(
            SAMPLE_ORDER, "Ergonomic keyboard", 80.0, "signed.jwt", client
        )

        self.assertTrue(result.allowed)
        self.assertEqual(result.order["item"]["description"], "Ergonomic keyboard")
        self.assertEqual(result.order["item"]["unitPrice"], 80.0)
        self.assertEqual(SAMPLE_ORDER["item"]["description"], "Standard keyboard")
        self.assertEqual(client.calls[0][2]["proposedPrice"], 80.0)

    def test_http_200_deny_leaves_order_unchanged(self):
        client = StubClient(
            {
                "decision": "deny",
                "error": "constraint_failed",
                "message": "proposedPrice must be <= 100",
            }
        )

        result = propose_substitution(
            SAMPLE_ORDER, "Premium keyboard", 120.0, "signed.jwt", client
        )

        self.assertFalse(result.allowed)
        self.assertEqual(result.order, SAMPLE_ORDER)
        self.assertIn("must be <= 100", result.explanation)

    @patch("portauth_chain.authorization.request.urlopen")
    def test_unreachable_portauth_fails_closed(self, urlopen):
        urlopen.side_effect = error.URLError("connection refused")
        client = PortAuthClient(timeout=0.1)

        result = propose_substitution(
            SAMPLE_ORDER, "Ergonomic keyboard", 80.0, "signed.jwt", client
        )

        self.assertFalse(result.allowed)
        self.assertEqual(result.order, SAMPLE_ORDER)
        self.assertIn("unreachable", result.explanation)

    @patch("portauth_chain.authorization.request.urlopen")
    def test_verification_failure_is_not_treated_as_a_decision(self, urlopen):
        body = json.dumps(
            {
                "decision": "deny",
                "error": "signature_invalid",
                "auditRecordId": "audit-deny",
                "message": "Credential signature is invalid",
            }
        ).encode()
        urlopen.side_effect = error.HTTPError(
            "http://127.0.0.1:3200/evaluate", 422, "Unprocessable Entity", {}, io.BytesIO(body)
        )
        client = PortAuthClient()

        with self.assertRaisesRegex(PortAuthError, "signature is invalid"):
            client.evaluate("bad.jwt", "agent:test", {"action": "x", "resource": "/x"})

    @patch("agents.procurement_demo.authorize")
    def test_client_delegates_to_shared_authorization(self, authorize):
        from portauth_chain.authorization import AuthorizationResult
        authorize.return_value = AuthorizationResult(True, "audit-1", http_status=200, response={
            "decision": "allow", "auditRecordId": "audit-1"})
        result = PortAuthClient().evaluate("jwt", "agent:test", {
            "action": "x", "resource": "/x", "amount": 80})
        self.assertEqual(result["auditRecordId"], "audit-1")
        self.assertEqual(authorize.call_args.kwargs["context"], {"amount": 80})


if __name__ == "__main__":
    unittest.main()
