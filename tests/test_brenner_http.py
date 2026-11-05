"""Actual receiver HTTP; deterministic PortAuth HTTP double, not real verification."""
import io
import json
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from brenner.receiver import Receiver
from brenner.server import make_server
from portauth_chain.authorization import authorize
from portauth_chain.header import encode_chain
import tests.test_brenner as contracts


class HttpTests(unittest.TestCase):
    setUpClass = classmethod(contracts.BrennerTests.setUpClass.__func__)

    def setUp(self):
        contracts.BrennerTests.setUp(self)
        self.server = make_server(self.receiver, port=0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop)
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def stop(self):
        self.server.shutdown()
        self.thread.join(timeout=3)
        self.server.server_close()

    def send(self, route, body, chain=None):
        req = Request(self.url + route, json.dumps(body).encode(), headers={
            "Content-Type": "application/json", "X-PortAuth-Chain": encode_chain(chain or self.chain),
            "Idempotency-Key": "http-action"})
        try:
            # The receiver's verifier timeout must expire first so it can return
            # a definite fail-closed 503 within the outer 10-second API budget.
            response = urlopen(req, timeout=10)
        except HTTPError as exc:
            response = exc
        with response:
            return response.status, json.load(response)

    def test_http_allow_and_unrouted_stub(self):
        self.assertEqual(self.send("/stub/accept", self.body)[0], 404)
        from brenner.integration import snapshot
        self.assertEqual(snapshot(self.path, self.binding)["order_count"], 0)
        self.assertEqual(self.send("/order/accept", self.body)[0], 200)

    def test_portauth_error_contract_over_shared_authorize(self):
        from unittest.mock import patch
        from brenner.integration import snapshot
        self.receiver.verifier = authorize
        for code in ("credential_expired", "signature_invalid", "audience_mismatch", "credential_revoked",
                     "tier1_revocation_unavailable", "permission_denied", "delegation_widened"):
            raw = json.dumps(dict(decision="deny", error=code, auditRecordId="engine-deny")).encode()
            failure = HTTPError("http://brenner-engine/evaluate/batch", 422, "deny", {}, io.BytesIO(raw))
            with patch("portauth_chain.authorization.request.urlopen", side_effect=failure):
                status, result = self.send("/order/accept", self.body)
            self.assertIn(status, (403, 503))
            self.assertEqual(result["audit_record_id"], "engine-deny")
            self.assertEqual(snapshot(self.path, self.binding)["order_count"], 0)

    def test_missing_headers_and_malformed_json(self):
        with self.assertRaises(HTTPError) as error:
            urlopen(Request(self.url + "/order/accept", b"not json"), timeout=5)
        error.exception.close()
        self.assertEqual(error.exception.code, 403)

    def test_real_unavailable_verifier_cannot_change_supplier_state(self):
        import socket
        from brenner.integration import snapshot
        self.receiver.verifier = authorize
        with socket.socket() as unavailable:
            unavailable.bind(("127.0.0.1", 0))  # reserved but deliberately not listening
            self.receiver.engine_url = f"http://127.0.0.1:{unavailable.getsockname()[1]}"
            status, result = self.send("/order/accept", self.body)
        self.assertEqual((status, result["constraint"]), (503, "verifier_unavailable"))
        self.assertEqual(snapshot(self.path, self.binding)["order_count"], 0)
