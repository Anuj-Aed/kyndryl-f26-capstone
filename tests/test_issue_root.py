import contextlib
import io
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from agents.procurement_demo import PortAuthError
from portauth_chain.issue_root import issue_request, issue_root, main, scenario_context
from portauth_chain.profiles import AGENTS, BUYER_AUDIENCE, DEMO_CONTEXT, root_claims

NOW = datetime(2026, 10, 15, 15, 0, tzinfo=timezone.utc)


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class RecordingOpener:
    def __init__(self, body):
        self.body = body
        self.requests = []

    def __call__(self, http_request, timeout):
        self.requests.append(http_request)
        return FakeResponse(json.dumps(self.body).encode())


class StubClient:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def evaluate(self, credential, presenter_id, request_context):
        self.calls.append((credential, presenter_id, request_context))
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class IssueRootTests(unittest.TestCase):
    def test_exported_odoo_context_uses_actual_identifiers_and_price(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "scenario.json"
            path.write_text(json.dumps({"authorizationContext": {"poId": "PO-1001", "lineId": "42",
                "originalPrice": 50, "currency": "USD"}, "vendorRef": "V-VENDOR", "amount": 55}))
            ctx, amount, vendor = scenario_context(path)
        self.assertEqual((ctx.po_id, ctx.line_id, ctx.original_price, amount, vendor),
                         ("PO-1001", "42", 50, 55, "V-VENDOR"))

    def test_issue_request_matches_root_profile(self):
        claims = root_claims(DEMO_CONTEXT, NOW)
        body = issue_request(claims)

        self.assertEqual(body["agentId"], AGENTS["coordinator"])
        self.assertEqual(body["audience"], BUYER_AUDIENCE)
        self.assertEqual(body["permissions"], claims["permissions"])
        self.assertEqual(body["constraints"], claims["constraints"])
        self.assertNotIn("validFrom", body)  # the issuer's own clock sets nbf
        self.assertEqual(body["validUntil"], "2026-10-16T22:00:00Z")

    def test_issue_root_sends_bearer_and_body(self):
        opener = RecordingOpener({"credentialId": "urn:uuid:1", "credential": "a.b.c"})

        result = issue_root(DEMO_CONTEXT, NOW, "http://issuer:3100/", "k", opener=opener)

        sent = opener.requests[0]
        self.assertEqual(sent.full_url, "http://issuer:3100/credentials/issue")
        self.assertEqual(sent.get_header("Authorization"), "Bearer k")
        sent_body = json.loads(sent.data)
        self.assertEqual(sent_body["agentId"], AGENTS["coordinator"])
        self.assertEqual(sent_body["validUntil"], "2026-10-16T22:00:00Z")
        self.assertEqual(result["credential"], "a.b.c")

    def test_issue_root_raises_when_issuer_unreachable(self):
        def refuse(http_request, timeout):
            raise OSError("connection refused")

        with self.assertRaisesRegex(PortAuthError, "unreachable"):
            issue_root(DEMO_CONTEXT, NOW, "http://issuer:3100", "k", opener=refuse)


class MainTests(unittest.TestCase):
    def run_main(self, evaluate_result):
        client = StubClient(evaluate_result)
        issued = {"credentialId": "urn:uuid:1", "credential": "root.jwt.token"}
        stdout, stderr = io.StringIO(), io.StringIO()
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "root.jwt"
            with patch("portauth_chain.issue_root.issue_root", return_value=issued), patch(
                "portauth_chain.issue_root.PortAuthClient", return_value=client
            ), contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                status = main(["--out", str(out)])
            saved = out.read_text(encoding="utf-8").strip()
        return status, saved, stdout.getvalue() + stderr.getvalue(), client

    def test_main_returns_zero_when_engine_allows(self):
        status, saved, output, client = self.run_main({"decision": "allow", "auditRecordId": "a1"})

        self.assertEqual(status, 0)
        self.assertEqual(saved, "root.jwt.token")
        self.assertIn("a1", output)
        credential, presenter, context = client.calls[0]
        self.assertEqual((credential, presenter), ("root.jwt.token", AGENTS["coordinator"]))
        self.assertEqual(context["vendorRef"], "V-VENDOR")
        self.assertEqual(context["authorizationContext"]["poId"], "P00001")

    def test_main_returns_one_on_deny(self):
        status, saved, output, _ = self.run_main({"decision": "deny", "error": "constraint_failed"})

        self.assertEqual(status, 1)
        self.assertEqual(saved, "root.jwt.token")
        self.assertIn("constraint_failed", output)

    def test_main_returns_one_when_engine_unreachable(self):
        status, saved, output, _ = self.run_main(PortAuthError("PortAuth is unreachable: refused"))

        self.assertEqual(status, 1)
        self.assertEqual(saved, "root.jwt.token")
        self.assertIn("unreachable", output)


if __name__ == "__main__":
    unittest.main()
