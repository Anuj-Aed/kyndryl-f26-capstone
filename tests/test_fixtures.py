import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from portauth_chain.fixtures import (
    CONTEXT_FIELDS,
    DENY_FIXTURES,
    ROOT_MUTATING,
    build_valid_chain,
    write_fixtures,
)
from portauth_chain.header import MAX_CHAIN_HEADER_BYTES, decode_chain, encode_chain
from portauth_chain.keys import KEY_NAMES, generate_private_jwk, kid_for, public_jwk
from portauth_chain.profiles import AGENTS, BUYER_AUDIENCE, BUYER_ISSUER_ID, DEMO_CONTEXT
from portauth_chain.tokens import decode_unverified, sign
from tests.chain_oracle import diagnose

NOW = datetime(2026, 10, 15, 15, 0, tzinfo=timezone.utc)


def make_signers():
    return {name: generate_private_jwk(kid_for(name)) for name in KEY_NAMES}


def jwks_by_issuer(signers):
    issuers = {"buyer_issuer": BUYER_ISSUER_ID, **AGENTS}
    return {issuers[name]: public_jwk(jwk) for name, jwk in signers.items()}


class ValidChainTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.signers = make_signers()
        cls.chain = build_valid_chain(cls.signers, DEMO_CONTEXT, NOW)

    def test_valid_chain_has_four_credentials(self):
        self.assertEqual(len(self.chain), 4)

    def test_authorization_context_is_byte_identical(self):
        def context_bytes(token):
            constraints = [c for c in decode_unverified(token)["constraints"] if c["field"] in CONTEXT_FIELDS]
            self.assertEqual(len(constraints), 4)
            return json.dumps(constraints, sort_keys=True, separators=(",", ":")).encode("utf-8")

        root_bytes = context_bytes(self.chain[0])
        for token in self.chain[1:]:
            self.assertEqual(context_bytes(token), root_bytes)

    def test_valid_chain_passes_oracle(self):
        self.assertIsNone(diagnose(self.chain, jwks_by_issuer(self.signers), BUYER_AUDIENCE, NOW))

    def test_valid_chain_builds_on_a_live_root(self):
        live_root = sign({**decode_unverified(self.chain[0]), "jti": "urn:uuid:live"}, self.signers["buyer_issuer"])

        chain = build_valid_chain(self.signers, DEMO_CONTEXT, NOW, root_token=live_root)

        self.assertEqual(chain[0], live_root)
        self.assertEqual(decode_unverified(chain[1])["delegatedFrom"], "urn:uuid:live")
        self.assertIsNone(diagnose(chain, jwks_by_issuer(self.signers), BUYER_AUDIENCE, NOW))

    def test_chain_header_roundtrip(self):
        self.assertEqual(decode_chain(encode_chain(self.chain)), self.chain)
        self.assertLess(len(encode_chain(self.chain)), MAX_CHAIN_HEADER_BYTES)

    def test_decode_chain_rejects_non_base64url(self):
        for value in ("not base64!", encode_chain([]) + "$", "eyJhIjoxfQ"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                decode_chain(value)


class DenyFixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.signers = make_signers()
        cls.jwks = jwks_by_issuer(cls.signers)

    def test_at_least_ten_deny_fixtures(self):
        self.assertGreaterEqual(len(DENY_FIXTURES), 10)
        self.assertEqual(len({f.name for f in DENY_FIXTURES}), len(DENY_FIXTURES))

    def test_six_widening_fixtures(self):
        widening = [f for f in DENY_FIXTURES if f.expected_error == "delegation_widened"]
        self.assertEqual(len(widening), 6)

    def test_each_fixture_proves_one_line(self):
        for fixture in DENY_FIXTURES:
            with self.subTest(fixture=fixture.name):
                self.assertTrue(fixture.proves.strip())
                self.assertNotIn("\n", fixture.proves)

    def test_each_deny_fixture_fails_for_its_stated_reason(self):
        for fixture in DENY_FIXTURES:
            with self.subTest(fixture=fixture.name):
                chain = fixture.build(self.signers, DEMO_CONTEXT, NOW)
                self.assertEqual(diagnose(chain, self.jwks, BUYER_AUDIENCE, NOW), fixture.expected_error)

    def test_deny_fixtures_build_on_a_live_root(self):
        live_root = sign({**decode_unverified(build_valid_chain(self.signers, DEMO_CONTEXT, NOW)[0]),
                          "jti": "urn:uuid:live"}, self.signers["buyer_issuer"])
        for fixture in DENY_FIXTURES:
            with self.subTest(fixture=fixture.name):
                chain = fixture.build(self.signers, DEMO_CONTEXT, NOW, live_root)
                self.assertEqual(chain[0] == live_root, fixture.name not in ROOT_MUTATING)
                self.assertEqual(diagnose(chain, self.jwks, BUYER_AUDIENCE, NOW), fixture.expected_error)

    def test_oversized_exceeds_header_limit(self):
        oversized = next(f for f in DENY_FIXTURES if f.name == "oversized")
        chain = oversized.build(self.signers, DEMO_CONTEXT, NOW)
        self.assertGreater(len(encode_chain(chain)), MAX_CHAIN_HEADER_BYTES)

    def test_write_fixtures_writes_every_fixture(self):
        with tempfile.TemporaryDirectory() as tmp:
            written = write_fixtures(Path(tmp), self.signers, DEMO_CONTEXT, NOW)

            self.assertEqual(len(written), len(DENY_FIXTURES) + 1)
            valid = json.loads((Path(tmp) / "valid.json").read_text(encoding="utf-8"))
            self.assertEqual(len(valid["credentials"]), 4)
            expired = json.loads((Path(tmp) / "deny" / "expired.json").read_text(encoding="utf-8"))
            self.assertEqual(expired["expectedError"], "credential_expired")
            self.assertTrue(expired["proves"])
            self.assertEqual(expired["presenterId"], AGENTS["payments"])
            self.assertEqual(expired["requestContext"]["journalCode"], "BNK1")
            self.assertLessEqual(expired["requestContext"]["amount"], 8000)


if __name__ == "__main__":
    unittest.main()
