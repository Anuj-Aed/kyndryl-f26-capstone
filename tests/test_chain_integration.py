"""Integration tests: a delegation chain crossing five components.

    profiles (mint claims) → keys (signer from env) → tokens (sign JWT)
        → header (X-PortAuth-Chain transport) → tokens (decode) → attenuation (verify)

Each test checks the chain at every hop, not only the final verdict, so a
failure points at the component boundary where it happened. The PortAuth
engine, network, and Odoo are outside the boundary.
"""

import json
import unittest
from datetime import datetime, timezone

import jwt
from jwt.algorithms import ECAlgorithm

from portauth_chain.attenuation import check_attenuation
from portauth_chain.header import MAX_CHAIN_HEADER_BYTES, decode_chain, encode_chain
from portauth_chain.keys import KEY_NAMES, encode_env_value, env_var, generate_private_jwk, kid_for, load_private_jwk, public_jwk
from portauth_chain.profiles import DEMO_CONTEXT, d1_claims, d2_claims, d3_claims, root_claims
from portauth_chain.tokens import decode_unverified, sign

NOW = datetime(2026, 10, 15, 15, 0, tzinfo=timezone.utc)
SIGNER_OF_LINK = ("buyer_issuer", "coordinator", "procurement", "ap")


def by_field(claims, field):
    return next(c for c in claims["constraints"] if c["field"] == field)


class ChainIntegrationTests(unittest.TestCase):
    def setUp(self):
        # Controlled condition: fresh keys passed through an injected environment, fixed clock.
        self.environ = {env_var(name): encode_env_value(generate_private_jwk(kid_for(name))) for name in KEY_NAMES}
        self.signers = {name: load_private_jwk(name, self.environ) for name in KEY_NAMES}

    def mint(self, widen_d2=None):
        root = root_claims(DEMO_CONTEXT, NOW)
        d1 = d1_claims(root, NOW)
        d2 = d2_claims(d1, NOW)
        if widen_d2:
            widen_d2(d2)
        d3 = d3_claims(d2, NOW)
        return [root, d1, d2, d3]

    def sign_all(self, claims, signer_names=SIGNER_OF_LINK):
        return [sign(link, self.signers[name]) for link, name in zip(claims, signer_names)]

    def transport(self, tokens):
        header = encode_chain(tokens)
        return header, decode_chain(header)

    def signature_ok(self, token, signer_name):
        key = ECAlgorithm.from_jwk(json.dumps(public_jwk(self.signers[signer_name])))
        try:
            jwt.decode(token, key=key, algorithms=["ES256"],
                       options={"verify_exp": False, "verify_nbf": False, "verify_aud": False, "verify_iat": False})
            return True
        except jwt.InvalidSignatureError:
            return False

    def attenuation_by_link(self, received_claims):
        return [check_attenuation(parent, child) for parent, child in zip(received_claims, received_claims[1:])]

    def test_minted_chain_survives_signing_and_transport(self):
        minted = self.mint()
        tokens = self.sign_all(minted)
        header, received = self.transport(tokens)

        # Hop 1, transport: under the 32 KiB limit, same four tokens out as in.
        self.assertLess(len(header), MAX_CHAIN_HEADER_BYTES)
        self.assertEqual(received, tokens)
        # Hop 2, signatures: each link verifies with the key of the agent that holds its parent.
        self.assertEqual([self.signature_ok(t, n) for t, n in zip(received, SIGNER_OF_LINK)], [True] * 4)
        # Hop 3, payload fidelity: decoded claims equal what profiles minted, types included.
        decoded = [decode_unverified(t) for t in received]
        self.assertEqual(decoded, minted)
        self.assertIsInstance(by_field(decoded[3], "authorizationContext.originalPrice")["value"], float)
        # Hop 4, links: each child names its parent.
        for parent, child in zip(decoded, decoded[1:]):
            self.assertEqual((child["iss"], child["delegatedFrom"]), (parent["sub"], parent["jti"]))
        # Final verdict: no link is wider than its parent.
        self.assertEqual(self.attenuation_by_link(decoded), [None, None, None])

    def test_widened_link_is_located_at_its_index(self):
        def raise_cap(d2):
            by_field(d2, "amount")["value"] = 15000

        tokens = self.sign_all(self.mint(widen_d2=raise_cap))
        _, received = self.transport(tokens)

        # Intermediate: transport and signatures are fine, so the fault is not crypto or encoding.
        self.assertEqual([self.signature_ok(t, n) for t, n in zip(received, SIGNER_OF_LINK)], [True] * 4)
        reasons = self.attenuation_by_link([decode_unverified(t) for t in received])
        # Located: only link root→d1→[d2] fails, and the reason names the rule and both values.
        self.assertIsNone(reasons[0])
        self.assertIn("raised limit from 12000 to 15000", reasons[1])
        self.assertIsNone(reasons[2])

    def test_child_edits_after_parent_is_signed_do_not_leak_into_parent(self):
        root = root_claims(DEMO_CONTEXT, NOW)
        root_token = sign(root, self.signers["buyer_issuer"])
        d1 = d1_claims(root, NOW)

        # The coordinator edits its child after the root was signed.
        by_field(d1, "vendorRef")["allowed"].append("V-OTHER")
        d1_token = sign(d1, self.signers["coordinator"])
        _, received = self.transport([root_token, d1_token])
        received_root, received_d1 = (decode_unverified(t) for t in received)

        # Intermediate: the in-memory root is unchanged too, so the signed root and the
        # minting code still agree on what the parent granted.
        self.assertEqual(by_field(root, "vendorRef")["allowed"], ["V-VENDOR"])
        self.assertEqual(by_field(received_root, "vendorRef")["allowed"], ["V-VENDOR"])
        self.assertEqual(by_field(received_d1, "vendorRef")["allowed"], ["V-VENDOR", "V-OTHER"])
        # Final: the receiver sees the widening.
        self.assertIn("V-OTHER", check_attenuation(received_root, received_d1))

    def test_wrong_signer_is_caught_at_signature_stage_not_attenuation(self):
        minted = self.mint()
        impostor = ("buyer_issuer", "procurement", "procurement", "ap")
        tokens = self.sign_all(minted, signer_names=impostor)
        _, received = self.transport(tokens)

        # Intermediate: claims are a valid narrowing, so attenuation alone would accept the chain.
        self.assertEqual(self.attenuation_by_link([decode_unverified(t) for t in received]), [None, None, None])
        # Located: the signature check against the expected holder fails at link 1 only.
        self.assertEqual([self.signature_ok(t, n) for t, n in zip(received, SIGNER_OF_LINK)], [True, False, True, True])


if __name__ == "__main__":
    unittest.main()
