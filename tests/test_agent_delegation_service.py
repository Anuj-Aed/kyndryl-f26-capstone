import json
import threading
import unittest
from datetime import datetime, timezone
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import patch

from agents.delegation_client import (
    AgentServiceError, delegate as remote_delegate, execute as remote_execute, isolated_mode,
)
from agents.delegation_service import create_server, delegate_chain, expire_payment_fixture
from portauth_chain.fixtures import build_valid_chain
from portauth_chain.keys import KEY_NAMES, encode_env_value, env_var, generate_private_jwk, kid_for
from portauth_chain.profiles import AGENTS, DEMO_CONTEXT
from portauth_chain.tokens import decode_unverified


class AgentDelegationServiceTests(unittest.TestCase):
    def setUp(self):
        self.keys = {name: generate_private_jwk(kid_for(name)) for name in KEY_NAMES}
        self.chain = build_valid_chain(self.keys, DEMO_CONTEXT, datetime.now(timezone.utc), bill_id="42")

    def environment(self, role):
        return {env_var(role): encode_env_value(self.keys[role])}

    def test_each_role_needs_only_its_own_private_key(self):
        coordinator = delegate_chain("coordinator", self.chain[:1], product_id=9,
                                     environ=self.environment("coordinator"))
        procurement = delegate_chain("procurement", coordinator, bill_id="42",
                                     environ=self.environment("procurement"))
        ap = delegate_chain("ap", procurement, environ=self.environment("ap"))
        self.assertEqual([decode_unverified(token)["sub"] for token in ap],
                         [AGENTS["coordinator"], AGENTS["procurement"], AGENTS["ap"], AGENTS["payments"]])
        self.assertEqual(next(c for c in decode_unverified(ap[1])["constraints"]
                              if c["field"] == "productId")["pattern"], "9")
        self.assertEqual(set(self.environment("coordinator")), {env_var("coordinator")})

    def test_role_cannot_sign_a_different_handoff(self):
        with self.assertRaises(ValueError):
            delegate_chain("payments", self.chain, environ=self.environment("payments"))
        with self.assertRaises(Exception):
            delegate_chain("procurement", self.chain[:1], bill_id="42",
                           environ=self.environment("procurement"))

    def test_ap_can_expire_only_the_registered_payments_leaf(self):
        before = decode_unverified(self.chain[-1])
        result = expire_payment_fixture(
            "ap", self.chain, environ=self.environment("ap"), now=datetime.now(timezone.utc))
        after = decode_unverified(result[-1])
        self.assertEqual(result[:-1], self.chain[:-1])
        self.assertEqual(after["jti"], before["jti"])
        self.assertLess(after["exp"], int(datetime.now(timezone.utc).timestamp()))
        with self.assertRaises(ValueError):
            expire_payment_fixture("procurement", self.chain, environ=self.environment("procurement"))

    def test_required_isolation_fails_closed_when_services_are_missing(self):
        with self.assertRaisesRegex(AgentServiceError, "required agent services"):
            isolated_mode({"PORTAUTH_AGENT_SERVICES_REQUIRED": "1"})

    def test_authenticated_http_service_returns_only_extended_chain(self):
        token = "service-token-that-is-at-least-thirty-two-bytes"
        environment = {**self.environment("coordinator"),
                       "PORTAUTH_AGENT_ODOO_KEY": "coordinator-only-key"}
        server = create_server("coordinator", api_token=token, environ=environment)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}"
            env = {"PORTAUTH_AGENT_COORDINATOR_URL": url,
                   "PORTAUTH_AGENT_COORDINATOR_TOKEN": token}
            result = remote_delegate("coordinator", self.chain[:1], product_id=9, environ=env)
            self.assertEqual(result[0], self.chain[0])
            self.assertEqual(decode_unverified(result[-1])["sub"], AGENTS["procurement"])
            self.assertEqual(next(c for c in decode_unverified(result[-1])["constraints"]
                                  if c["field"] == "productId")["pattern"], "9")
            bad = Request(url + "/delegate", data=json.dumps({"chain": self.chain[:1]}).encode(),
                          headers={"Content-Type": "application/json"}, method="POST")
            try:
                urlopen(bad)
            except HTTPError as denied:
                try:
                    self.assertEqual(denied.code, 403)
                finally:
                    denied.close()
            else:
                self.fail("delegation service accepted a request without its bearer token")
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_procurement_service_owns_its_odoo_action(self):
        token = "service-token-that-is-at-least-thirty-two-bytes"
        environment = {**self.environment("procurement"),
                       "PORTAUTH_AGENT_ODOO_KEY": "procurement-only-key"}
        calls = []

        def fake_http(url, body=None, headers=None, **_):
            calls.append((url, body, headers))
            return 200, True

        with patch("agents.delegation_service.http_json", side_effect=fake_http):
            server = create_server("procurement", api_token=token, environ=environment)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                client = {"PORTAUTH_AGENT_PROCUREMENT_URL": f"http://127.0.0.1:{server.server_port}",
                          "PORTAUTH_AGENT_PROCUREMENT_TOKEN": token}
                status, body = remote_execute("procurement", {
                    "checkpoint": "amend", "chain": self.chain[:2], "key": "isolated-amend",
                    "binding": {"line_id": 7, "substitute_product_id": 9},
                    "proposal": {"unit_price": "52.45"}}, environ=client)
            finally:
                server.shutdown()
                server.server_close()
                thread.join()
        self.assertEqual((status, body), (200, True))
        self.assertTrue(calls[0][0].endswith("/json/2/purchase.order.line/write"))
        self.assertEqual(calls[0][2]["Authorization"], "Bearer procurement-only-key")
        self.assertNotIn(env_var("coordinator"), environment)
        self.assertNotIn(env_var("ap"), environment)

    def test_payments_service_cannot_run_another_roles_action(self):
        token = "service-token-that-is-at-least-thirty-two-bytes"
        server = create_server("payments", api_token=token,
                               environ={"PORTAUTH_AGENT_ODOO_KEY": "payments-only-key"})
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            client = {"PORTAUTH_AGENT_PAYMENTS_URL": f"http://127.0.0.1:{server.server_port}",
                      "PORTAUTH_AGENT_PAYMENTS_TOKEN": token}
            with self.assertRaises(Exception):
                remote_execute("payments", {
                    "checkpoint": "post", "chain": self.chain, "key": "wrong-role",
                    "binding": {"bill_id": 1}, "proposal": {}}, environ=client)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


if __name__ == "__main__":
    unittest.main()
