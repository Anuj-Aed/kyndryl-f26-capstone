import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "custom_addons" / "portauth_odoo"))

from policy_map import POLICY_MAP  # noqa: E402

DOC = ROOT / "docs" / "odoo-policy-map.md"
REFUSALS = (
    "unsupported_post_route", "unsupported_financial_path", "account.move._post",
    "account.move", "account.move.line", "account.payment", "account.bank.statement.line",
    "account.partial.reconcile", "account.full.reconcile", "payment.transaction",
    "account.payment.method.line",
)


def table_rows(text):
    rows = [line for line in text.splitlines() if line.startswith("|")]
    return [[cell.strip() for cell in line.strip().strip("|").split("|")] for line in rows]


class PolicyMapDocTests(unittest.TestCase):
    def setUp(self):
        self.text = DOC.read_text(encoding="utf-8")
        header, divider, *self.data = table_rows(self.text)
        self.header = header

    def test_doc_table_matches_map(self):
        self.assertEqual(len(self.data), 3)
        for row, expected in zip(self.data, POLICY_MAP):
            self.assertEqual(len(row), len(self.header))
            self.assertTrue(all(row))
            plain = [cell.replace("`", "") for cell in row]
            self.assertEqual(plain, [
                expected["method"], expected["operation"], expected["resource"],
                ", ".join(expected["context_fields"]), expected["state_read"],
                expected["constraints_checked"], expected["downstream_records"],
            ])

    def test_map_rows_are_complete_and_unique(self):
        keys = {"method", "operation", "resource", "state_read", "context_fields",
                "constraints_checked", "downstream_records"}
        self.assertEqual(len(POLICY_MAP), 3)
        for row in POLICY_MAP:
            self.assertEqual(set(row), keys)
            self.assertTrue(all(row.values()))
            self.assertIsInstance(row["context_fields"], tuple)
        for key in ("method", "operation"):
            self.assertEqual(len({row[key] for row in POLICY_MAP}), 3)

    def test_not_covered_names_the_refusals(self):
        not_covered = self.text.split("## Not covered", 1)[1]
        for name in REFUSALS:
            self.assertIn(name, not_covered)


if __name__ == "__main__":
    unittest.main()
