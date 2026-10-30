"""Individually counted contracts for every signed evaluation attack (offline)."""
import unittest
from datetime import datetime, timezone

from evaluation.cases import ADVERSARIAL_CASES
from portauth_chain.fixtures import build_valid_chain
from portauth_chain.profiles import BUYER_AUDIENCE, DEMO_CONTEXT
from tests.chain_oracle import diagnose
from tests.test_fixtures import make_signers, jwks_by_issuer

NOW = datetime(2026, 10, 15, 15, tzinfo=timezone.utc)


class EvaluationAttackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.signers = make_signers()
        cls.public = jwks_by_issuer(cls.signers)

    def test_positive_control(self):
        chain = build_valid_chain(self.signers, DEMO_CONTEXT, NOW, bill_id="103")
        self.assertIsNone(diagnose(chain, self.public, BUYER_AUDIENCE, NOW))


def _attack_test(fixture):
    def test(self):
        chain = fixture.build(self.signers, DEMO_CONTEXT, NOW, bill_id="103")
        self.assertEqual(diagnose(chain, self.public, BUYER_AUDIENCE, NOW), fixture.expected_error)
    test.__doc__ = fixture.proves
    return test


for _fixture in ADVERSARIAL_CASES:
    setattr(EvaluationAttackTests, "test_attack_" + _fixture.name, _attack_test(_fixture))
