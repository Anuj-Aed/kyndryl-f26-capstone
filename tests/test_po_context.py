import base64
import copy
import json
import unittest
from datetime import datetime, timezone

from portauth_chain.po_context import (
    ProfileError,
    baseline_from_chain,
    bill_binding_from_chain,
    price_increase_pct,
)
from portauth_chain.profiles import DEMO_CONTEXT, d1_claims, d2_claims, root_claims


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

    def test_malformed_and_oversized_payloads_never_echo_credentials(self):
        duplicate = base64.urlsafe_b64encode(b'{"constraints":[],"constraints":[]}').decode().rstrip("=")
        for chain in ([], ["secret"], ["h.###.secret"], ["h." + "a" * 32768 + ".secret"],
                      [f"h.{duplicate}.secret"], [token({"constraints": None})]):
            with self.subTest(), self.assertRaises(ProfileError) as caught:
                baseline_from_chain(chain)
            self.assertNotIn("secret", str(caught.exception))
