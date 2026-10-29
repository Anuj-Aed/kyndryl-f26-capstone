import unittest

from brenner.setup import public_snapshot, trust_entries
from portauth_chain.keys import generate_private_jwk, kid_for, public_jwk
from portauth_chain.profiles import AGENTS, BUYER_ISSUER_ID


class SetupTests(unittest.TestCase):
    def test_public_snapshot_pins_one_key_and_rejects_private_material(self):
        private = generate_private_jwk(kid_for("buyer_issuer"))
        self.assertEqual(public_snapshot({"keys": [public_jwk(private)]})["keys"][0]["kid"], private["kid"])
        for jwks in ({"keys": [private]}, {"keys": []}, {"keys": [public_jwk(private)] * 2}):
            with self.assertRaises(ValueError):
                public_snapshot(jwks)

    def test_only_approved_signers_registered(self):
        rows = trust_entries()
        self.assertEqual({r["issuerId"] for r in rows}, {BUYER_ISSUER_ID, AGENTS["coordinator"], AGENTS["procurement"], AGENTS["ap"]})
        self.assertTrue(all(r["jwksUri"].startswith("http://brenner-jwks:8080/") for r in rows))

    def test_live_configuration_cannot_preserve_fail_open_overrides(self):
        from unittest.mock import patch
        from brenner.live_check import configure_root
        row = {"issuerId": BUYER_ISSUER_ID}
        with patch("brenner.live_check.http", side_effect=[(204, None), (201, {})]) as http:
            configure_root("http://127.0.0.1:3400", {}, row, [{"issuer_id": BUYER_ISSUER_ID}])
        self.assertEqual([c.args[3] for c in http.call_args_list], ["DELETE", "POST"])

    def test_live_http_supports_native_empty_204_response(self):
        import io
        from unittest.mock import patch
        from brenner.live_check import http
        class Empty(io.BytesIO):
            status = 204
        with patch("brenner.live_check.urlopen", return_value=Empty()):
            self.assertEqual(http("http://localhost/admin/issuers/key", method="DELETE"), (204, None))


if __name__ == "__main__":
    unittest.main()
