import base64
import copy
import json
import unittest
from datetime import datetime, timezone

from portauth_chain.po_context import (
    ProfileError,
    baseline_from_chain,
    bill_binding_from_chain,
    payment_scope_from_chain,
    price_increase_pct,
)
from portauth_chain.profiles import DEMO_CONTEXT, d1_claims, d2_claims, d3_claims, root_claims


def token(claims):
    payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()
    return f"header.{payload}.signature"


class POContextTests(unittest.TestCase):
    def setUp(self):
        self.root = root_claims(DEMO_CONTEXT, datetime.now(timezone.utc))
        self.child = d1_claims(self.root, datetime.now(timezone.utc))

    def test_existing_root_and_delegate_profiles_supply_same_baseline(self):
        result = baseline_from_chain([token(self.root), token(self.child)])
        self.assertEqual((result.po_id, result.line_id, result.original_price, result.currency),
                         ("P00001", "1", 1000, "USD"))

    def test_baseline_is_not_the_latest_unit_price(self):
        self.assertAlmostEqual(price_increase_pct(104.9, 100), 4.9)
        self.assertAlmostEqual(price_increase_pct(107.8, 100), 7.8)
        for price, increase in ((102, 2), (104.04, 4.04), (106.1208, 6.1208)):
            self.assertAlmostEqual(price_increase_pct(price, 100), increase)
        self.assertEqual(price_increase_pct(105, 100), 5)

    def test_nonfinite_zero_and_non_numeric_values_are_rejected(self):
        for price in (True, None, "105", float("inf"), float("nan"), -1, 10 ** 400):
            with self.subTest(price=str(price)[:20]), self.assertRaises(ProfileError):
                price_increase_pct(price, 100)
        for baseline in (0, -1, True, float("inf"), float("nan")):
            with self.subTest(baseline=baseline), self.assertRaises(ProfileError):
                price_increase_pct(100, baseline)

    def test_absent_duplicate_or_non_exact_profile_bindings_are_rejected(self):
        for mutate in (
            lambda c: c["constraints"].pop(),
            lambda c: c["constraints"].append(copy.deepcopy(c["constraints"][-1])),
            lambda c: c["constraints"][2].update(matchType="prefix"),
            lambda c: c["constraints"][4].update(value=0),
            lambda c: c["constraints"][4].update(operator="lte"),
            lambda c: c["constraints"][4].update(currency="EUR"),
            lambda c: c["constraints"][5].update(allowed=["USD", "EUR"]),
        ):
            root = copy.deepcopy(self.root)
            mutate(root)
            with self.assertRaises(ProfileError):
                baseline_from_chain([token(root)])

    def test_leaf_cannot_supply_a_different_baseline(self):
        self.child["constraints"][4]["value"] = 1100
        with self.assertRaises(ProfileError):
            baseline_from_chain([token(self.root), token(self.child)])

    def test_bill_binding_from_leaf(self):
        d2 = d2_claims(self.child, datetime.now(timezone.utc), bill_id="103")
        self.assertEqual(bill_binding_from_chain([token(self.root), token(self.child), token(d2)]), "103")

    def test_bill_binding_missing_duplicate_or_glob_rejected(self):
        bound = {"type": "StringPatternConstraint", "field": "billId", "matchType": "exact", "pattern": "103"}
        for mutate in (
            lambda c: None,
            lambda c: c["constraints"].extend([bound, dict(bound, pattern="104")]),
            lambda c: c["constraints"].append(dict(bound, matchType="restricted_glob")),
            lambda c: c["constraints"].append(dict(bound, type="EnumeratedListConstraint")),
            lambda c: c["constraints"].append(dict(bound, pattern="0")),
            lambda c: c["constraints"].append(dict(bound, pattern="1" * 19)),
            lambda c: c["constraints"].append(dict(bound, pattern=103)),
        ):
            leaf = copy.deepcopy(self.child)
            mutate(leaf)
            with self.subTest(), self.assertRaises(ProfileError) as caught:
                bill_binding_from_chain([token(leaf)])
            self.assertNotIn(token(leaf).split(".")[1], str(caught.exception))

    def payment_chain(self, mutate=None):
        now = datetime.now(timezone.utc)
        d2 = d2_claims(self.child, now, bill_id="103")
        d3 = d3_claims(d2, now)
        if mutate is not None:
            mutate(d3)
        return [token(self.root), token(self.child), token(d2), token(d3)]

    def test_payment_scope_from_d3_leaf(self):
        self.assertEqual(payment_scope_from_chain(self.payment_chain()), ("BNK1",))
        self.assertEqual(payment_scope_from_chain(tuple(self.payment_chain())), ("BNK1",))

    def test_payment_scope_requires_d3_shaped_leaf(self):
        now = datetime.now(timezone.utc)
        d2 = d2_claims(self.child, now, bill_id="103")
        journal = {"type": "EnumeratedListConstraint", "field": "journalCode", "allowed": ["BNK1"]}

        def journals(d3):
            return [c for c in d3["constraints"] if c.get("field") == "journalCode"][0]

        refused = {
            "d2 leaf": [token(self.root), token(self.child), token(d2)],
            "d1 leaf": [token(self.root), token(self.child)],
            "empty chain": [],
            "not a chain": "secret.payload.secret",
            "malformed leaf": [token(self.root), "h.###.secret"],
        }
        for name, mutate in {
            "lifetime over 30 minutes": lambda c: c.update(exp=c["iat"] + 1801),
            "float lifetime": lambda c: c.update(exp=float(c["exp"])),
            "boolean iat": lambda c: c.update(iat=True),
            "missing exp": lambda c: c.pop("exp"),
            "missing iat": lambda c: c.pop("iat"),
            "duplicate journal constraint": lambda c: c["constraints"].append(dict(journal)),
            "wrong constraint type": lambda c: journals(c).update(type="StringPatternConstraint"),
            "empty journal list": lambda c: journals(c).update(allowed=[]),
            "non-string journal": lambda c: journals(c).update(allowed=[1]),
            "journal list not a list": lambda c: journals(c).update(allowed="BNK1"),
            "missing journal list": lambda c: journals(c).pop("allowed"),
        }.items():
            refused[name] = self.payment_chain(mutate)
        messages = set()
        for name, chain in refused.items():
            with self.subTest(case=name), self.assertRaises(ProfileError) as caught:
                payment_scope_from_chain(chain)
            messages.add(str(caught.exception))
            self.assertNotIn("secret", str(caught.exception))
        self.assertEqual(len(messages), 1)

    def test_payment_scope_accepts_lifetime_at_the_window(self):
        chain = self.payment_chain(lambda c: c.update(exp=c["iat"] + 1800))
        self.assertEqual(payment_scope_from_chain(chain), ("BNK1",))
        chain = self.payment_chain(lambda c: c.update(exp=c["iat"] + 60))
        self.assertEqual(payment_scope_from_chain(chain), ("BNK1",))

    def test_malformed_and_oversized_payloads_never_echo_credentials(self):
        duplicate = base64.urlsafe_b64encode(b'{"constraints":[],"constraints":[]}').decode().rstrip("=")
        for chain in ([], ["secret"], ["h.###.secret"], ["h." + "a" * 32768 + ".secret"],
                      [f"h.{duplicate}.secret"], [token({"constraints": None})]):
            with self.subTest(), self.assertRaises(ProfileError) as caught:
                baseline_from_chain(chain)
            self.assertNotIn("secret", str(caught.exception))
