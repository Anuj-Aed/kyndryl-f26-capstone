import copy
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import jwt
from jwt.algorithms import ECAlgorithm

from portauth_chain.delegator import DelegationError, Delegator
from portauth_chain.keys import encode_env_value, env_var, generate_private_jwk, kid_for, public_jwk
from portauth_chain.profiles import AGENTS, delegate
from portauth_chain.tokens import decode_unverified, sign
from portauth_chain.wallet import Wallet, WalletError

NOW = datetime(2026, 10, 26, 12, 0, tzinfo=timezone.utc)


def parent_claims(constraints=None):
    return {
        "iss": "trusted-issuer",
        "sub": AGENTS["coordinator"],
        "aud": "portauth-engine",
        "jti": "parent-id",
        "permissions": ["po:read"],
        "constraints": copy.deepcopy(constraints or []),
        "iat": int(NOW.timestamp()),
        "exp": int(NOW.timestamp()) + 3600,
    }


def constraint_cases():
    return {
        "NumericLimitConstraint": (
            {"type": "NumericLimitConstraint", "field": "amount", "operator": "lte", "value": 100},
            {"value": 90},
            {"value": 101},
        ),
        "TemporalWindowConstraint": (
            {
                "type": "TemporalWindowConstraint",
                "field": "time",
                "validFrom": "09:00",
                "validUntil": "17:00",
                "daysOfWeek": ["Mon", "Tue"],
            },
            {"validFrom": "10:00", "validUntil": "16:00", "daysOfWeek": ["Mon"]},
            {"validFrom": "08:00"},
        ),
        "EnumeratedListConstraint": (
            {"type": "EnumeratedListConstraint", "field": "vendor", "allowed": ["v1", "v2"], "denied": ["v9"]},
            {"allowed": ["v1"], "denied": ["v9", "v8"]},
            {"allowed": ["v1", "v2", "v3"]},
        ),
        "StringPatternConstraint": (
            {"type": "StringPatternConstraint", "field": "path", "pattern": "/po/", "matchType": "prefix"},
            {"pattern": "/po/123"},
            {"pattern": "/p"},
        ),
        "CumulativeLimitConstraint": (
            {
                "type": "CumulativeLimitConstraint",
                "id": "spend",
                "field": "amount",
                "maxAmount": 500,
                "period": "day",
                "scope": "credential",
            },
            {"maxAmount": 400},
            {"maxAmount": 501},
        ),
        "UsageLimitConstraint": (
            {
                "type": "UsageLimitConstraint",
                "id": "uses",
                "maxUses": 4,
                "period": "day",
                "scope": "credential",
            },
            {"maxUses": 2},
            {"scope": "agent"},
        ),
    }


class WalletTests(unittest.TestCase):
    def setUp(self):
        self.issuer_key = generate_private_jwk(kid_for("buyer_issuer"))
        self.coordinator_key = generate_private_jwk(kid_for("coordinator"))
        self.procurement_key = generate_private_jwk(kid_for("procurement"))
        self.environ = {
            env_var("coordinator"): encode_env_value(self.coordinator_key),
            env_var("procurement"): encode_env_value(self.procurement_key),
        }

    def root_token(self, claims=None):
        return sign(claims or parent_claims(), self.issuer_key)

    def load_wallet(self, path, key_name="coordinator"):
        return Wallet.load(path, key_name, self.environ)

    def test_loads_raw_jwt_and_matching_agent_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "root.jwt"
            token = self.root_token()
            path.write_text(token, encoding="utf-8")

            wallet = self.load_wallet(path)

        self.assertEqual(wallet.chain, (token,))
        self.assertEqual(wallet.parent_claims["sub"], AGENTS["coordinator"])

    def test_loads_json_array_and_fixture_credentials(self):
        token = self.root_token()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "chain.json"
            for content in (json.dumps([token]), json.dumps({"credentials": [token]})):
                path.write_text(content, encoding="utf-8")
                self.assertEqual(self.load_wallet(path).chain, (token,))

    def test_rejects_empty_or_invalid_chain_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "chain.json"
            for content in ("", "{}", "not a jwt"):
                with self.subTest(content=content):
                    path.write_text(content, encoding="utf-8")
                    with self.assertRaises(WalletError):
                        self.load_wallet(path)
            with self.assertRaises(WalletError):
                self.load_wallet(Path(tmp) / "missing.jwt")

    def test_rejects_missing_key_and_wrong_agent_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "root.jwt"
            path.write_text(self.root_token(), encoding="utf-8")
            with self.assertRaisesRegex(WalletError, "cannot load signing key"):
                Wallet.load(path, "ap", {})
            with self.assertRaisesRegex(WalletError, "does not own"):
                self.load_wallet(path, "procurement")

    def test_rejects_broken_existing_chain_link(self):
        root = parent_claims()
        child = delegate(root, AGENTS["procurement"], root["permissions"], [], NOW)
        child["delegatedFrom"] = "wrong-parent"
        token_chain = [self.root_token(root), sign(child, self.coordinator_key)]

        with self.assertRaisesRegex(WalletError, "delegatedFrom"):
            Wallet(token_chain, "procurement", self.procurement_key)

    def test_append_rejects_child_signed_by_another_key(self):
        wallet = Wallet([self.root_token()], "coordinator", self.coordinator_key)
        claims = delegate(wallet.parent_claims, AGENTS["procurement"], ["po:read"], [], NOW)
        wrong_key = copy.deepcopy(self.procurement_key)
        wrong_key["kid"] = self.coordinator_key["kid"]

        with self.assertRaisesRegex(WalletError, "signature does not match"):
            wallet.append(sign(claims, wrong_key))

    def test_mints_signs_appends_and_saves_child(self):
        with tempfile.TemporaryDirectory() as tmp:
            wallet = Wallet([self.root_token()], "coordinator", self.coordinator_key)
            child_token = Delegator(wallet).mint_child(
                AGENTS["procurement"], ["po:read"], [], NOW
            )
            path = wallet.save(Path(tmp) / "nested" / "chain.json")

            restored = Wallet.load(path, "procurement", self.environ)

        self.assertEqual(len(wallet.chain), 2)
        self.assertEqual(len(restored.chain), 2)
        self.assertEqual(decode_unverified(child_token)["iss"], AGENTS["coordinator"])
        self.assertEqual(restored.parent_claims["sub"], AGENTS["procurement"])

    def test_saved_chain_does_not_contain_private_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            wallet = Wallet([self.root_token()], "coordinator", self.coordinator_key)
            path = wallet.save(Path(tmp) / "chain.json")

            content = path.read_text(encoding="utf-8")

        self.assertNotIn('"d"', content)

    def test_repeated_mint_rejects_before_signing_and_preserves_wallet(self):
        wallet = Wallet([self.root_token()], "coordinator", self.coordinator_key)
        delegator = Delegator(wallet)
        delegator.mint_child(AGENTS["procurement"], ["po:read"], [], NOW)
        before = wallet.chain
        parent_before = wallet.parent_claims

        with patch("portauth_chain.delegator.sign", wraps=sign) as signer:
            with self.assertRaisesRegex(DelegationError, "does not own the leaf"):
                delegator.mint_child(AGENTS["ap"], ["po:read"], [], NOW)
            signer.assert_not_called()

        self.assertEqual(wallet.chain, before)
        self.assertEqual(wallet.parent_claims, parent_before)

    def test_public_append_rejects_stale_signer_and_preserves_wallet(self):
        wallet = Wallet([self.root_token()], "coordinator", self.coordinator_key)
        Delegator(wallet).mint_child(AGENTS["procurement"], ["po:read"], [], NOW)
        before = wallet.chain
        parent_before = wallet.parent_claims
        claims = delegate(parent_before, AGENTS["ap"], ["po:read"], [], NOW)

        with self.assertRaisesRegex(WalletError, "does not own the leaf"):
            wallet.append(sign(claims, self.coordinator_key))

        self.assertEqual(wallet.chain, before)
        self.assertEqual(wallet.parent_claims, parent_before)

    def test_reload_next_agent_key_signs_valid_second_delegation(self):
        wallet = Wallet([self.root_token()], "coordinator", self.coordinator_key)
        Delegator(wallet).mint_child(AGENTS["procurement"], ["po:read"], [], NOW)
        before = wallet.chain
        with tempfile.TemporaryDirectory() as tmp:
            path = wallet.save(Path(tmp) / "chain.json")
            procurement = self.load_wallet(path, "procurement")
            token = Delegator(procurement).mint_child(AGENTS["ap"], ["po:read"], [], NOW)

        claims = jwt.decode(token, ECAlgorithm.from_jwk(json.dumps(public_jwk(self.procurement_key))),
                            algorithms=["ES256"], options={"verify_exp": False, "verify_aud": False})
        self.assertEqual(claims["iss"], AGENTS["procurement"])
        self.assertEqual(claims["sub"], AGENTS["ap"])
        self.assertEqual(claims["delegatedFrom"], wallet.parent_claims["jti"])
        self.assertEqual(procurement.chain, (*before, token))
        self.assertEqual(wallet.chain, before)

    def test_rejects_wider_child_without_appending(self):
        constraints = [{"type": "NumericLimitConstraint", "field": "amount", "operator": "lte", "value": 100}]
        wallet = Wallet([self.root_token(parent_claims(constraints))], "coordinator", self.coordinator_key)
        before = wallet.chain

        with self.assertRaisesRegex(DelegationError, "raised limit"):
            Delegator(wallet).mint_child(
                AGENTS["procurement"],
                ["po:read"],
                [{"type": "NumericLimitConstraint", "field": "amount", "operator": "lte", "value": 101}],
                NOW,
            )

        self.assertEqual(wallet.chain, before)

    def test_child_expiry_is_capped_by_parent(self):
        claims = parent_claims()
        claims["exp"] = int(NOW.timestamp()) + 60
        wallet = Wallet([self.root_token(claims)], "coordinator", self.coordinator_key)

        token = Delegator(wallet).mint_child(AGENTS["procurement"], ["po:read"], [], NOW)

        self.assertEqual(decode_unverified(token)["exp"], claims["exp"])

    def test_rejects_invalid_mint_arguments(self):
        wallet = Wallet([self.root_token()], "coordinator", self.coordinator_key)
        delegator = Delegator(wallet)
        with self.assertRaisesRegex(DelegationError, "child agent"):
            delegator.mint_child("", ["po:read"], [], NOW)
        with self.assertRaisesRegex(DelegationError, "timezone-aware"):
            delegator.mint_child("agent:child", ["po:read"], [], datetime(2026, 10, 26))
        with self.assertRaisesRegex(DelegationError, "expiry"):
            delegator.mint_child("agent:child", ["po:read"], [], NOW, True)
        with self.assertRaisesRegex(DelegationError, "permissions"):
            delegator.mint_child("agent:child", "po:read", [], NOW)
        with self.assertRaisesRegex(DelegationError, "constraints"):
            delegator.mint_child("agent:child", ["po:read"], None, NOW)

    def test_rejects_parent_without_required_claims(self):
        claims = parent_claims()
        del claims["exp"]
        wallet = Wallet([self.root_token(claims)], "coordinator", self.coordinator_key)

        with self.assertRaisesRegex(DelegationError, "cannot build child"):
            Delegator(wallet).mint_child("agent:child", ["po:read"], [], NOW)

    def test_rejects_child_constraint_that_cannot_be_checked(self):
        parent_constraint = {
            "type": "NumericLimitConstraint",
            "field": "amount",
            "operator": "lte",
            "value": 100,
        }
        wallet = Wallet([self.root_token(parent_claims([parent_constraint]))], "coordinator", self.coordinator_key)

        with self.assertRaisesRegex(DelegationError, "cannot verify child attenuation"):
            Delegator(wallet).mint_child("agent:child", ["po:read"], [{}], NOW)

    def test_does_not_append_if_signing_or_append_fails(self):
        wallet = Wallet([self.root_token()], "coordinator", self.coordinator_key)
        delegator = Delegator(wallet)
        before = wallet.chain
        with patch("portauth_chain.delegator.sign", side_effect=ValueError("sign failed")):
            with self.assertRaisesRegex(DelegationError, "cannot sign or append"):
                delegator.mint_child("agent:child", ["po:read"], [], NOW)
        self.assertEqual(wallet.chain, before)

        with patch.object(wallet, "append", side_effect=WalletError("append failed")):
            with self.assertRaisesRegex(DelegationError, "cannot sign or append"):
                delegator.mint_child("agent:child", ["po:read"], [], NOW)
        self.assertEqual(wallet.chain, before)


class DelegatorConstraintTests(unittest.TestCase):
    def setUp(self):
        self.coordinator_key = generate_private_jwk(kid_for("coordinator"))

    def wallet_for(self, constraint):
        claims = parent_claims([constraint])
        token = sign(claims, generate_private_jwk(kid_for("buyer_issuer")))
        return Wallet([token], "coordinator", self.coordinator_key)

    def test_narrows_every_supported_constraint_type(self):
        for constraint_type, (parent_constraint, narrower, _) in constraint_cases().items():
            with self.subTest(constraint_type=constraint_type):
                child_constraint = {**parent_constraint, **narrower}
                wallet = self.wallet_for(parent_constraint)

                token = Delegator(wallet).mint_child(
                    AGENTS["procurement"], ["po:read"], [child_constraint], NOW
                )

                self.assertEqual(len(wallet.chain), 2)
                self.assertEqual(decode_unverified(token)["constraints"], [child_constraint])

    def test_rejects_widening_every_supported_constraint_type(self):
        for constraint_type, (parent_constraint, _, wider) in constraint_cases().items():
            with self.subTest(constraint_type=constraint_type):
                child_constraint = {**parent_constraint, **wider}
                wallet = self.wallet_for(parent_constraint)
                before = wallet.chain

                with self.assertRaises(DelegationError):
                    Delegator(wallet).mint_child(
                        AGENTS["procurement"], ["po:read"], [child_constraint], NOW
                    )

                self.assertEqual(wallet.chain, before)


if __name__ == "__main__":
    unittest.main()
