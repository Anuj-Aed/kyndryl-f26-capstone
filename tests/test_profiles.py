import json
import unittest
from datetime import datetime, timezone
from pathlib import Path

from portauth_chain.attenuation import check_attenuation
from portauth_chain.profiles import (
    AGENTS,
    DEMO_CONTEXT,
    KNOWN_CONSTRAINT_TYPES,
    OPERATIONS,
    d1_claims,
    d2_claims,
    d3_claims,
    next_friday_expiry,
    root_claims,
)

EXAMPLE = Path(__file__).resolve().parent.parent / "examples" / "root-credential.json"
THURSDAY_3PM_UTC = datetime(2026, 10, 15, 15, 0, tzinfo=timezone.utc)
VOLATILE = {"jti", "iat", "nbf"}


def utc(*args):
    return datetime(*args, tzinfo=timezone.utc)


def by_field(claims, field):
    return next(c for c in claims["constraints"] if c["field"] == field)


class RootProfileTests(unittest.TestCase):
    def setUp(self):
        self.root = root_claims(DEMO_CONTEXT, THURSDAY_3PM_UTC)

    def test_root_matches_documented_example(self):
        example = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        strip = lambda claims: {k: v for k, v in claims.items() if k not in VOLATILE}
        self.assertEqual(strip(self.root), strip(example))

    def test_root_grants_every_operation_and_cap(self):
        self.assertEqual(self.root["permissions"], list(OPERATIONS))
        cap = by_field(self.root, "amount")
        self.assertEqual((cap["type"], cap["operator"], cap["value"]), ("NumericLimitConstraint", "lte", 12000))

    def test_root_limits_vendors(self):
        vendors = by_field(self.root, "vendorRef")
        self.assertEqual(vendors["allowed"], ["V-VENDOR"])

    def test_every_root_constraint_is_typed(self):
        for constraint in self.root["constraints"]:
            self.assertIn(constraint["type"], KNOWN_CONSTRAINT_TYPES)

    def test_root_carries_authorization_context(self):
        self.assertEqual(by_field(self.root, "authorizationContext.poId")["pattern"], "P00001")
        self.assertEqual(by_field(self.root, "authorizationContext.poId")["matchType"], "exact")
        self.assertEqual(by_field(self.root, "authorizationContext.lineId")["pattern"], "1")
        price = by_field(self.root, "authorizationContext.originalPrice")
        self.assertEqual((price["operator"], price["value"]), ("eq", 1000.0))
        self.assertEqual(by_field(self.root, "authorizationContext.currency")["allowed"], ["USD"])

    def test_root_expires_friday(self):
        self.assertEqual(self.root["exp"], int(utc(2026, 10, 16, 22).timestamp()))


class DelegationProfileTests(unittest.TestCase):
    def setUp(self):
        self.now = THURSDAY_3PM_UTC
        self.root = root_claims(DEMO_CONTEXT, self.now)
        self.d1 = d1_claims(self.root, self.now, product_id=105)
        self.d2 = d2_claims(self.d1, self.now)
        self.d3 = d3_claims(self.d2, self.now)

    def test_d1_no_wider_than_root(self):
        self.assertIsNone(check_attenuation(self.root, self.d1))

    def test_d2_no_wider_than_d1(self):
        self.assertIsNone(check_attenuation(self.d1, self.d2))

    def test_d3_no_wider_than_d2(self):
        self.assertIsNone(check_attenuation(self.d2, self.d3))

    def test_links_continue(self):
        for parent, child, agent in (
            (self.root, self.d1, "procurement"),
            (self.d1, self.d2, "ap"),
            (self.d2, self.d3, "payments"),
        ):
            self.assertEqual(child["iss"], parent["sub"])
            self.assertEqual(child["delegatedFrom"], parent["jti"])
            self.assertEqual(child["sub"], AGENTS[agent])
            self.assertEqual(child["aud"], parent["aud"])
            self.assertNotEqual(child["jti"], parent["jti"])

    def test_d1_caps_price_increase_at_five_percent(self):
        cap = by_field(self.d1, "priceIncreasePct")
        self.assertEqual((cap["operator"], cap["value"]), ("lte", 5))

    def test_d1_binds_exact_approved_product_and_children_preserve_it(self):
        expected = {"type": "StringPatternConstraint", "field": "productId",
                    "matchType": "exact", "pattern": "105"}
        self.assertEqual(by_field(self.d1, "productId"), expected)
        self.assertEqual(by_field(self.d2, "productId"), expected)
        self.assertEqual(by_field(self.d3, "productId"), expected)
        self.assertIsNone(check_attenuation(self.root, self.d1))

    def test_d1_rejects_invalid_product_id(self):
        for product_id in (0, -1, "", "0", "abc", True):
            with self.subTest(product_id=product_id), self.assertRaises(ValueError):
                d1_claims(self.root, self.now, product_id=product_id)

    def test_child_cannot_remove_or_change_product_binding(self):
        for mutation in ("remove", "change"):
            child = d2_claims(self.d1, self.now)
            if mutation == "remove":
                child["constraints"] = [c for c in child["constraints"] if c["field"] != "productId"]
            else:
                by_field(child, "productId")["pattern"] = "106"
            self.assertIsNotNone(check_attenuation(self.d1, child))

    def test_d2_drops_purchase_order_write(self):
        self.assertNotIn("purchase_order:write_line", self.d2["permissions"])
        self.assertIn("vendor_bill:post", self.d2["permissions"])

    def test_d3_caps_payment_at_8000_and_bnk1(self):
        self.assertEqual(self.d3["permissions"], ["vendor_payment:register", "vendor_remittance:send"])
        self.assertEqual(by_field(self.d3, "amount")["value"], 8000)
        self.assertEqual(by_field(self.d3, "journalCode")["allowed"], ["BNK1"])

    def test_d3_window_is_thirty_minutes(self):
        self.assertEqual(self.d3["exp"] - self.d3["iat"], 30 * 60)

    def test_not_before_tolerates_clock_skew(self):
        for claims in (self.root, self.d1, self.d2, self.d3):
            self.assertEqual(claims["iat"] - claims["nbf"], 60)

    def test_d3_never_outlives_parent(self):
        parent = dict(self.d2, exp=int(self.now.timestamp()) + 10 * 60)
        self.assertEqual(d3_claims(parent, self.now)["exp"], parent["exp"])

    def test_child_shares_no_mutable_state_with_parent(self):
        by_field(self.d1, "vendorRef")["allowed"].append("V-OTHER")
        self.d1["permissions"].append("x:y")
        self.assertEqual(by_field(self.root, "vendorRef")["allowed"], ["V-VENDOR"])
        self.assertNotIn("x:y", self.root["permissions"])

    def test_every_delegation_constraint_is_typed(self):
        for claims in (self.d1, self.d2, self.d3):
            for constraint in claims["constraints"]:
                self.assertIn(constraint["type"], KNOWN_CONSTRAINT_TYPES)


class BillBindingTest(unittest.TestCase):
    def setUp(self):
        self.now = THURSDAY_3PM_UTC
        self.root = root_claims(DEMO_CONTEXT, self.now)
        self.d1 = d1_claims(self.root, self.now)
        self.d2_bound = d2_claims(self.d1, self.now, bill_id="103")

    def test_d2_bill_id_appends_exact_binding(self):
        self.assertEqual(
            self.d2_bound["constraints"][-1],
            {"type": "StringPatternConstraint", "field": "billId", "matchType": "exact", "pattern": "103"},
        )

    def test_d2_without_bill_id_is_unchanged(self):
        d2 = d2_claims(self.d1, self.now)
        self.assertFalse([c for c in d2["constraints"] if c["field"] == "billId"])
        self.assertEqual(d2["constraints"], self.d1["constraints"])

    def test_d3_retains_single_bill_binding(self):
        d3 = d3_claims(self.d2_bound, self.now)
        self.assertEqual(
            [c for c in d3["constraints"] if c["field"] == "billId"],
            [self.d2_bound["constraints"][-1]],
        )

    def test_bill_bound_chain_attenuates(self):
        d3 = d3_claims(self.d2_bound, self.now)
        self.assertIsNone(check_attenuation(self.d1, self.d2_bound))
        self.assertIsNone(check_attenuation(self.d2_bound, d3))

    def test_invalid_bill_id_rejected(self):
        for bad in ("", "0", "abc", " 103", "01", 103):
            with self.subTest(bill_id=bad), self.assertRaises(ValueError):
                d2_claims(self.d1, self.now, bill_id=bad)


class FridayExpiryTests(unittest.TestCase):
    def test_expiry_thursday_is_next_day(self):
        self.assertEqual(next_friday_expiry(THURSDAY_3PM_UTC), utc(2026, 10, 16, 22))

    def test_expiry_friday_before_five_is_same_day(self):
        self.assertEqual(next_friday_expiry(utc(2026, 10, 16, 21, 59)), utc(2026, 10, 16, 22))

    def test_expiry_friday_at_or_after_five_rolls_a_week(self):
        self.assertEqual(next_friday_expiry(utc(2026, 10, 16, 22)), utc(2026, 10, 23, 22))

    def test_expiry_follows_daylight_saving(self):
        # US clocks fall back on 2026-11-01, so 17:00 Chicago is 23:00 UTC on 2026-11-06.
        self.assertEqual(next_friday_expiry(utc(2026, 11, 3, 12)), utc(2026, 11, 6, 23))


if __name__ == "__main__":
    unittest.main()
