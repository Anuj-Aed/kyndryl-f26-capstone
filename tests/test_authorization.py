import io
import json
import unittest
from http.client import IncompleteRead
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from unittest.mock import Mock
from urllib.error import HTTPError, URLError

from portauth_chain.authorization import authorize


class AuthorizationTests(unittest.TestCase):
    def call(self, response=None, **changes):
        opener = Mock(return_value=io.BytesIO(json.dumps(response if response is not None else {
            "decision": "allow", "auditRecordId": "audit-123"
        }).encode()))
        args = dict(credentials="signed.jwt", presenter_id="agent:test",
                    operation="purchase_order:write_line", resource="/po/1",
                    context={"amount": 80, "authorizationContext": {"poId": "1"}},
                    engine_url="http://engine:3200", opener=opener)
        args.update(changes)
        return authorize(**args), opener

    def test_single_request_and_decision_id(self):
        result, opener = self.call()
        self.assertTrue(result.allowed)
        self.assertEqual(result.decision_id, "audit-123")
        sent = opener.call_args.args[0]
        self.assertEqual(sent.full_url, "http://engine:3200/evaluate")
        self.assertEqual(json.loads(sent.data), {
            "credential": "signed.jwt", "presenterId": "agent:test",
            "requestContext": {"action": "purchase_order:write_line", "resource": "/po/1",
                               "amount": 80, "authorizationContext": {"poId": "1"}}})

    def test_chain_and_idempotency(self):
        result, opener = self.call(credentials=("root.jwt", "child.jwt"), idempotency_key="attempt-1")
        sent = opener.call_args.args[0]
        self.assertTrue(result.allowed)
        self.assertEqual(sent.full_url, "http://engine:3200/evaluate/batch")
        self.assertEqual(json.loads(sent.data)["credentials"], ["root.jwt", "child.jwt"])
        self.assertEqual(sent.get_header("Idempotency-key"), "attempt-1")

    def test_invalid_inputs_never_call_engine(self):
        for change in ({"credentials": None}, {"credentials": ""}, {"credentials": []},
                       {"credentials": [123]}, {"credentials": [""]}, {"presenter_id": ""},
                       {"operation": ""}, {"resource": ""}, {"context": []},
                       {"context": {"amount": float("nan")}}, {"idempotency_key": "bad key"},
                       {"context": {"action": "override"}}, {"context": {"resource": "/override"}}):
            with self.subTest(change=change):
                result, opener = self.call(**change)
                self.assertFalse(result.allowed)
                self.assertIsNone(result.decision_id)
                opener.assert_not_called()

    def test_engine_denials_preserve_decision_id(self):
        for code in ("permission_denied", "constraint_failed", "delegation_widened"):
            result, _ = self.call({"decision": "deny", "auditRecordId": "deny-1", "error": code})
            self.assertFalse(result.allowed)
            self.assertEqual(result.error, code)
            self.assertEqual(result.decision_id, "deny-1")

    def test_malformed_responses_fail_closed(self):
        for response in ([], "allow", {"decision": "allow"}, {"decision": "allow", "auditRecordId": 1},
                         {"decision": True, "auditRecordId": "x"},
                         {"decision": "allow", "auditRecordId": "x", "error": []},
                         {"decision": "allow", "auditRecordId": "x", "message": []},
                         {"decision": "allow", "auditRecordId": "x", "error": "signature_invalid"}):
            with self.subTest(response=response):
                result, _ = self.call(response)
                self.assertFalse(result.allowed)
                self.assertIsNone(result.decision_id)

    def test_bad_json_and_network_errors_fail_closed(self):
        for failure in (URLError("offline"), TimeoutError(), OSError("offline"), IncompleteRead(b"partial", 10)):
            result, _ = self.call(opener=Mock(side_effect=failure))
            self.assertFalse(result.allowed)
            self.assertIsNone(result.decision_id)
        response = io.BytesIO()
        with unittest.mock.patch.object(response, "read", side_effect=IncompleteRead(b"partial", 10)):
            result, _ = self.call(opener=Mock(return_value=response))
        self.assertFalse(result.allowed)
        result, _ = self.call(opener=Mock(return_value=io.BytesIO(b"not JSON")))
        self.assertFalse(result.allowed)

    def test_http_errors_never_allow(self):
        for status, body in ((422, {"decision": "deny", "error": "signature_invalid",
                                   "message": "Credential signature is invalid", "auditRecordId": "deny-2"}),
                             (500, {"decision": "allow", "auditRecordId": "fake"})):
            failure = HTTPError("http://engine/evaluate", status, "failure", {},
                                io.BytesIO(json.dumps(body).encode()))
            result, _ = self.call(opener=Mock(side_effect=failure))
            self.assertFalse(result.allowed)
            self.assertEqual(result.decision_id, "deny-2" if status == 422 else None)

    def test_real_http_transport_against_local_stub(self):
        received = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                received.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"decision":"allow","auditRecordId":"http-audit"}')

            def log_message(self, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            result = authorize(credentials=["root.jwt", "child.jwt"], presenter_id="agent:test",
                               operation="vendor_bill:post", resource="/bills/1", context={"amount": 80},
                               engine_url=f"http://127.0.0.1:{server.server_port}")
            self.assertTrue(result.allowed)
            self.assertEqual(result.decision_id, "http-audit")
            self.assertEqual(received[0][0], "/evaluate/batch")
            self.assertEqual(received[0][1]["requestContext"]["amount"], 80)
        finally:
            server.shutdown()
            thread.join(timeout=2)
            server.server_close()


if __name__ == "__main__":
    unittest.main()
