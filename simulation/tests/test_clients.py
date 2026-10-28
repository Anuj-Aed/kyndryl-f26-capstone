import io
import json
import unittest
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.error import HTTPError, URLError

from portauth_chain.header import decode_chain
from simulation.clients import ActionResult, IntegrationError, LiveBackend, http_json
from simulation.tests.support import ServiceDouble


class Response(io.BytesIO):
    status = 200


class Bridge:
    def __init__(self):
        self.double = ServiceDouble()

    def preflight(self):
        return self.double.preflight()

    def prepare(self, request):
        return self.double.prepare(request)

    def snapshot(self, binding):
        return self.double.snapshot(binding)

    def vendor_request(self, action, binding, proposal, chain):
        return {"action": action, "namespace": binding["namespace"], "proposal": proposal}

    def resolve_action(self, action, binding, key, status, body):
        return dict(ActionResult("DENY" if status == 403 else "PERMIT", "priceIncreasePct" if status == 403 else "",
                                 "native-decision", "native-audit", "denied" if status == 403 else "committed").__dict__)

    def export_evidence(self, binding, actions):
        return self.double.export_evidence(binding, actions)


class ClientTests(unittest.TestCase):
    def setUp(self):
        self.requests = []
        self.responses = []
        self.bridge = Bridge()
        self.client = LiveBackend(bridge=self.bridge, environ=self.bridge.double.environ, opener=self.open)
        self.binding = {"namespace": "test", "database": "demo", "api_keys": {"procurement": "proc-secret", "ap": "ap-secret", "payments": "pay-secret"},
                        "line_id": 12, "bill_id": 18, "substitute_product_id": 22, "journal_ids": {"BNK1": 31}}
        self.proposal = {"unit_price": "52.45", "total": "5245.00", "journal_code": "BNK1"}
        self.chain = ["root.jwt.token", "child.jwt.token"]

    def open(self, request, timeout):
        self.requests.append(request)
        self.assertGreater(timeout, 0)
        return Response(json.dumps(self.responses.pop(0)).encode())

    def test_preflight_requires_actual_capabilities_and_role_keys(self):
        self.assertEqual(len(self.client.preflight()["audiences"]), 2)
        self.bridge.preflight = lambda: {"capabilities": [], "audiences": ["a", "b"]}
        with self.assertRaisesRegex(IntegrationError, "capabilities"):
            self.client.preflight()

    def test_guarded_write_headers_and_body(self):
        self.responses = [True]
        result = self.client.perform("amend", self.binding, self.proposal, self.chain, "logical-key")
        request = self.requests[0]
        self.assertEqual(request.full_url, "http://localhost:8069/json/2/purchase.order.line/write")
        self.assertEqual(request.get_header("Authorization"), "Bearer proc-secret")
        self.assertEqual(request.get_header("X-odoo-database"), "demo")
        self.assertEqual(list(decode_chain(request.get_header("X-portauth-chain"))), self.chain)
        self.assertEqual(request.get_header("Idempotency-key"), "logical-key")
        self.assertEqual(json.loads(request.data)["vals"], {"product_id": 22, "price_unit": 52.45})
        self.assertEqual(result.decision_id, "native-decision")

    def test_payment_repeat_reuses_one_wizard_and_payload(self):
        self.responses = [[77], {"type": "ir.actions.act_window_close"}, {"type": "ir.actions.act_window_close"}]
        self.client.perform("pay", self.binding, self.proposal, self.chain, "same-key")
        self.client.perform("pay_repeat", self.binding, self.proposal, self.chain, "same-key")
        self.assertEqual(len(self.requests), 3)
        self.assertEqual(self.requests[1].data, self.requests[2].data)
        self.assertEqual(self.requests[1].get_header("Idempotency-key"), self.requests[2].get_header("Idempotency-key"))
        self.assertIn("/create", self.requests[0].full_url)
        self.assertEqual(json.loads(self.requests[0].data)["context"]["active_ids"], [18])
        self.assertEqual(self.requests[0].get_header("Authorization"), "Bearer pay-secret")
        self.assertEqual(self.requests[0].get_header("Idempotency-key"), "same-key:wizard")
        self.assertEqual(self.requests[1].get_header("Authorization"), "Bearer pay-secret")

    def test_post_uses_ap_key_and_exact_bill_without_rewriting(self):
        self.responses = [None]
        self.client.perform("post", self.binding, self.proposal, self.chain, "post-key")
        request = self.requests[0]
        self.assertTrue(request.full_url.endswith("/account.move/action_post"))
        self.assertEqual(request.get_header("Authorization"), "Bearer ap-secret")
        self.assertEqual(json.loads(request.data), {"ids": [18]})

    def test_repeat_cannot_silently_reuse_wizard_with_changed_inputs(self):
        self.responses = [[77], True]
        self.client.perform("pay", self.binding, self.proposal, self.chain, "same-key")
        for binding, proposal, chain in (
            ({**self.binding, "bill_id": 99}, self.proposal, self.chain),
            ({**self.binding, "journal_ids": {"BNK1": 99}}, self.proposal, self.chain),
            (self.binding, {**self.proposal, "total": "5246.00"}, self.chain),
            (self.binding, self.proposal, self.chain + ["different-leaf"]),
        ):
            with self.subTest(binding=binding["bill_id"], total=proposal["total"], chain=chain):
                with self.assertRaisesRegex(IntegrationError, "repeated payment changed"):
                    self.client.perform("pay_repeat", binding, proposal, chain, "same-key")
        self.assertEqual(len(self.requests), 2)

    def test_invalid_wizard_ids_never_submit_financial_mutation(self):
        for value in (0, -1, True, "77"):
            with self.subTest(value=value):
                self.responses = [[value]]
                self.requests.clear()
                with self.assertRaisesRegex(IntegrationError, "wizard"):
                    self.client.perform("pay", self.binding, self.proposal, self.chain, "key")
                self.assertEqual(len(self.requests), 1)

    def test_payment_timeout_does_not_retry_or_allocate_another_key(self):
        calls = []
        def transport(request, timeout):
            calls.append(request)
            if len(calls) == 1:
                return Response(b'[77]')
            raise URLError("SECRET complete-response-body")
        self.client.opener = transport
        with self.assertRaisesRegex(IntegrationError, "outcome may be uncertain"):
            self.client.perform("pay", self.binding, self.proposal, self.chain, "original-key")
        self.assertEqual([r.get_header("Idempotency-key") for r in calls], ["original-key:wizard", "original-key"])

    def test_payment_wizard_failure_never_submits_payment(self):
        self.responses = [{"error": "unavailable"}]
        with self.assertRaisesRegex(IntegrationError, "wizard"):
            self.client.perform("pay", self.binding, self.proposal, self.chain, "key")
        self.assertEqual(len(self.requests), 1)

    def test_vendor_receives_chain_and_explicit_payload_mapping(self):
        self.responses = [{"accepted": True}]
        self.client.perform("accept", self.binding, self.proposal, self.chain, "key")
        request = self.requests[0]
        self.assertEqual(request.full_url, "http://localhost:3300/order/accept")
        self.assertEqual(json.loads(request.data)["proposal"], self.proposal)
        self.assertIsNone(request.get_header("Authorization"))

    def test_http_error_body_cannot_be_mistaken_for_success(self):
        def denied(request, timeout):
            raise HTTPError(request.full_url, 403, "Forbidden", {}, io.BytesIO(b'{"message":"denied"}'))
        self.client.opener = denied
        result = self.client.perform("amend", self.binding, self.proposal, self.chain, "key")
        self.assertEqual(result.status, "DENY")
        self.assertEqual(result.constraint, "priceIncreasePct")

    def test_http_500_is_not_a_policy_denial(self):
        def failed(request, timeout):
            raise HTTPError(request.full_url, 500, "Error", {}, io.BytesIO(b'{}'))
        self.client.opener = failed
        with self.assertRaisesRegex(IntegrationError, "HTTP 500"):
            self.client.perform("amend", self.binding, self.proposal, self.chain, "key")

    def test_transport_failure_does_not_expose_response_or_secret(self):
        def failed(*args, **kwargs):
            raise URLError("Bearer secret-token")
        with self.assertRaises(IntegrationError) as raised:
            http_json("http://localhost/test", {}, opener=failed)
        self.assertNotIn("secret-token", str(raised.exception))

    def test_error_body_read_failure_is_safe_and_uncertain(self):
        class Broken(io.BytesIO):
            def read(self, *args):
                raise OSError("SECRET response body")
        def failed(*args, **kwargs):
            raise HTTPError("http://localhost/test", 403, "Forbidden", {}, Broken())
        with self.assertRaises(IntegrationError) as raised:
            http_json("http://localhost/test", {}, opener=failed)
        self.assertIn("uncertain", str(raised.exception))
        self.assertNotIn("SECRET", str(raised.exception))

    def test_non_json_and_oversized_responses_fail_without_echoing_body(self):
        for raw in (b'SECRET non-json', b'x' * (4 * 1024 * 1024 + 1)):
            with self.subTest(size=len(raw)), self.assertRaises(IntegrationError) as raised:
                http_json("http://localhost/test", {}, opener=lambda *args, **kwargs: Response(raw))
            self.assertNotIn("SECRET", str(raised.exception))

    def test_native_verdict_must_agree_with_http(self):
        def denied(request, timeout):
            raise HTTPError(request.full_url, 403, "Forbidden", {}, io.BytesIO(b'{}'))
        self.client.opener = denied
        self.bridge.resolve_action = lambda *args: dict(ActionResult("PERMIT", "", "id", "audit", "committed").__dict__)
        with self.assertRaisesRegex(IntegrationError, "disagrees"):
            self.client.perform("amend", self.binding, self.proposal, self.chain, "key")

    def test_http_200_native_denial_is_not_a_permit(self):
        self.responses = [{"decision": "deny"}]
        self.bridge.resolve_action = lambda *args: dict(ActionResult("DENY", "amount", "id", "audit", "denied").__dict__)
        result = self.client.perform("accept", self.binding, self.proposal, self.chain, "key")
        self.assertEqual(result.status, "DENY")

    def test_missing_native_decision_and_unknown_status_rejected(self):
        with self.assertRaises(IntegrationError):
            ActionResult("PERMIT", outcome="committed")
        with self.assertRaises(IntegrationError):
            ActionResult("ALLOW", decision_id="id")

    def test_url_credentials_rejected(self):
        with self.assertRaises(IntegrationError):
            http_json("http://username:secret@localhost/test", {}, opener=self.open)

    def test_redirect_cannot_forward_role_key_or_chain(self):
        requests = []
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length", "0")))
                requests.append(self.path)
                self.send_response(302)
                self.send_header("Location", "/redirect-target")
                self.end_headers()
                self.wfile.write(b'{}')

            def do_GET(self):
                requests.append(self.path)
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{}')

            def log_message(self, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            status, body = http_json(f"http://127.0.0.1:{server.server_port}/original", {},
                                     {"Authorization": "Bearer role-key", "X-PortAuth-Chain": "private-chain"})
            self.assertEqual(status, 302)
            self.assertEqual(requests, ["/original"])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
