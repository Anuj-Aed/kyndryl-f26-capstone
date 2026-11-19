import unittest

from scripts.configure_company_trust import public_snapshot, trust_entries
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

if __name__ == "__main__":
    unittest.main()
