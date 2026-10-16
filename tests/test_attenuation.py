import copy
import unittest

from portauth_chain.attenuation import check_attenuation

PARENT = {
    "permissions": ["a:read", "a:write"],
    "exp": 2000,
    "constraints": [
        {"type": "NumericLimitConstraint", "field": "amount", "operator": "lte", "value": 100},
        {"type": "EnumeratedListConstraint", "field": "vendor", "allowed": ["v1", "v2"], "denied": ["v9"]},
        {"type": "StringPatternConstraint", "field": "po", "pattern": "P1", "matchType": "exact"},
        {"type": "StringPatternConstraint", "field": "path", "pattern": "/po/", "matchType": "prefix"},
        {
            "type": "TemporalWindowConstraint",
            "field": "timestamp",
            "validFrom": "09:00",
            "validUntil": "17:00",
            "daysOfWeek": ["Mon", "Tue"],
        },
        {"type": "CumulativeLimitConstraint", "id": "spend", "field": "amount", "maxAmount": 500, "period": "day"},
        {"type": "UsageLimitConstraint", "id": "uses", "maxUses": 3, "period": "day", "scope": "credential"},
    ],
}


def child_with(**changes):
    child = copy.deepcopy(PARENT)
    for index, update in changes.get("constraints", {}).items():
        child["constraints"][index].update(update)
    for key, value in changes.items():
        if key != "constraints":
            child[key] = value
    return child


class AttenuationTests(unittest.TestCase):
    def assertWider(self, child, reason_fragment):
        reason = check_attenuation(PARENT, child)
        self.assertIsNotNone(reason)
        self.assertIn(reason_fragment, reason)

    def test_identical_child_is_not_wider(self):
        self.assertIsNone(check_attenuation(PARENT, copy.deepcopy(PARENT)))

    def test_tighter_child_is_not_wider(self):
        child = child_with(
            permissions=["a:read"],
            exp=1500,
            constraints={
                0: {"value": 50},
                1: {"allowed": ["v1"], "denied": ["v9", "v8"]},
                3: {"pattern": "/po/123"},
                4: {"validFrom": "10:00", "validUntil": "16:00", "daysOfWeek": ["Mon"]},
                5: {"maxAmount": 100},
                6: {"maxUses": 1},
            },
        )
        child["constraints"].append({"type": "NumericLimitConstraint", "field": "extra", "operator": "lte", "value": 1})
        self.assertIsNone(check_attenuation(PARENT, child))

    def test_added_permission_is_wider(self):
        self.assertWider(child_with(permissions=["a:read", "a:write", "a:delete"]), "a:delete")

    def test_dropped_constraint_is_wider(self):
        child = copy.deepcopy(PARENT)
        del child["constraints"][2]
        self.assertWider(child, "dropped")

    def test_numeric_raised_limit_is_wider(self):
        self.assertWider(child_with(constraints={0: {"value": 101}}), "raised")

    def test_numeric_operator_change_is_wider(self):
        self.assertWider(child_with(constraints={0: {"operator": "gte"}}), "Operator")

    def test_numeric_eq_change_is_wider(self):
        parent = {"permissions": [], "constraints": [{"type": "NumericLimitConstraint", "field": "p", "operator": "eq", "value": 10}]}
        child = copy.deepcopy(parent)
        child["constraints"][0]["value"] = 11
        self.assertIsNotNone(check_attenuation(parent, child))

    def test_enumerated_added_value_is_wider(self):
        self.assertWider(child_with(constraints={1: {"allowed": ["v1", "v2", "v3"]}}), "v3")

    def test_enumerated_removed_denied_is_wider(self):
        self.assertWider(child_with(constraints={1: {"denied": []}}), "v9")

    def test_string_exact_change_is_wider(self):
        self.assertWider(child_with(constraints={2: {"pattern": "P2"}}), "po")

    def test_string_prefix_shortened_is_wider(self):
        self.assertWider(child_with(constraints={3: {"pattern": "/p"}}), "path")

    def test_temporal_added_day_is_wider(self):
        self.assertWider(child_with(constraints={4: {"daysOfWeek": ["Mon", "Sat"]}}), "Sat")

    def test_temporal_earlier_start_is_wider(self):
        self.assertWider(child_with(constraints={4: {"validFrom": "08:00"}}), "08:00")

    def test_cumulative_raised_limit_is_wider(self):
        self.assertWider(child_with(constraints={5: {"maxAmount": 501}}), "501")

    def test_usage_scope_change_is_wider(self):
        self.assertWider(child_with(constraints={6: {"scope": "agent"}}), "Scope")

    def test_later_expiry_is_wider(self):
        self.assertWider(child_with(exp=2001), "expir")

    def test_empty_parent_allow_list_admits_nothing(self):
        # PortAuth (JavaScript) treats [] as present, so a child cannot add values to it.
        parent = {"permissions": [], "constraints": [{"type": "EnumeratedListConstraint", "field": "v", "allowed": []}]}
        child = {"permissions": [], "constraints": [{"type": "EnumeratedListConstraint", "field": "v", "allowed": ["x"]}]}
        self.assertIsNotNone(check_attenuation(parent, child))

    def test_empty_parent_days_admit_no_days(self):
        parent = {"permissions": [], "constraints": [{"type": "TemporalWindowConstraint", "field": "t", "daysOfWeek": []}]}
        child = {"permissions": [], "constraints": [{"type": "TemporalWindowConstraint", "field": "t", "daysOfWeek": ["Mon"]}]}
        self.assertIsNotNone(check_attenuation(parent, child))

    def test_malformed_constraint_is_rejected_not_raised(self):
        # A delegator must fail closed on a constraint it cannot read, never crash mid-mint.
        cases = {
            "missing operator": {"type": "NumericLimitConstraint", "field": "amount", "value": 100},
            "non-numeric limit": {"type": "CumulativeLimitConstraint", "field": "amount", "maxAmount": "lots"},
            "missing pattern": {"type": "StringPatternConstraint", "field": "po", "matchType": "exact"},
        }
        for label, constraint in cases.items():
            with self.subTest(label):
                parent = {"permissions": [], "constraints": [constraint]}
                reason = check_attenuation(parent, copy.deepcopy(parent))
                self.assertIsNotNone(reason)
                self.assertIn("malformed", reason)

    def test_unknown_parent_type_cannot_be_attenuated(self):
        parent = {"permissions": [], "constraints": [{"type": "GeoFenceConstraint", "field": "geo"}]}
        self.assertIsNotNone(check_attenuation(parent, copy.deepcopy(parent)))


if __name__ == "__main__":
    unittest.main()
