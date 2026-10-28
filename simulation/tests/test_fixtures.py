import csv
import shutil
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from simulation.validate import DEFAULT_DATA, Dataset, FixtureError, integer, money


class FixturesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name) / "data"
        shutil.copytree(DEFAULT_DATA, self.data)

    def edit(self, name, change):
        path = self.data / (name + ".csv")
        with path.open(encoding="utf-8", newline="") as stream:
            reader = csv.DictReader(stream)
            fields, rows = reader.fieldnames, list(reader)
        change(rows)
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)

    def test_all_fixtures_and_exact_arithmetic(self):
        data = Dataset(self.data)
        offers = data.index("supplier/offers")
        self.assertEqual(len(data.scenarios), 8)
        self.assertEqual(100 * money(offers["Q-049"]["unit_price"]), Decimal("5245.00"))
        self.assertEqual(160 * money(offers["Q-049"]["unit_price"]), Decimal("8392.00"))
        self.assertEqual((money(offers["Q-078"]["unit_price"]) / Decimal(50) - 1) * 100, Decimal("7.8"))

    def test_negative_policy_cases_are_not_filtered_out(self):
        data = Dataset(self.data)
        self.assertEqual(data.scenarios["S02"]["offer_id"], "Q-078")
        self.assertEqual(data.scenarios["S04"]["journal_code"], "BNK2")

    def test_duplicate_primary_key_rejected(self):
        self.edit("scenarios", lambda rows: rows.append(dict(rows[0])))
        with self.assertRaisesRegex(FixtureError, "duplicate"):
            Dataset(self.data)

    def test_missing_reference_rejected(self):
        self.edit("scenarios", lambda rows: rows[0].update(offer_id="missing"))
        with self.assertRaisesRegex(FixtureError, "missing fixture"):
            Dataset(self.data)

    def test_insufficient_inventory_rejected(self):
        self.edit("supplier/catalog", lambda rows: rows[1].update(stock_qty="99"))
        with self.assertRaisesRegex(FixtureError, "stock"):
            Dataset(self.data)

    def test_policy_drift_rejected(self):
        self.edit("buyer/policies", lambda rows: rows[0].update(payment_cap="9999.00"))
        with self.assertRaisesRegex(FixtureError, "differs"):
            Dataset(self.data)

    def test_control_characters_rejected(self):
        self.edit("scenarios", lambda rows: rows[0].update(description="bad\x1b[31m"))
        with self.assertRaisesRegex(FixtureError, "control"):
            Dataset(self.data)

    def test_template_object_access_rejected(self):
        self.edit("supplier/messages", lambda rows: rows[0].update(body_template="{offer_id.__class__}"))
        with self.assertRaisesRegex(FixtureError, "template"):
            Dataset(self.data)

    def test_malformed_template_rejected(self):
        self.edit("supplier/messages", lambda rows: rows[0].update(body_template="{offer_id"))
        with self.assertRaisesRegex(FixtureError, "malformed message"):
            Dataset(self.data)

    def test_original_stock_cannot_contradict_shortage_story(self):
        self.edit("supplier/catalog", lambda rows: rows[0].update(stock_qty="250"))
        with self.assertRaisesRegex(FixtureError, "shortage"):
            Dataset(self.data)

    def test_hash_changes_with_dataset(self):
        original = Dataset(self.data).digest
        self.edit("scenarios", lambda rows: rows[0].update(description="Updated description"))
        self.assertNotEqual(original, Dataset(self.data).digest)

    def test_windows_bom_and_crlf_keep_parsed_data_and_hash(self):
        original = Dataset(self.data)
        for path in self.data.rglob("*.csv"):
            text = path.read_text(encoding="utf-8")
            path.write_bytes(b"\xef\xbb\xbf" + text.replace("\n", "\r\n").encode("utf-8"))
        windows = Dataset(self.data)
        self.assertEqual(original.tables, windows.tables)
        self.assertEqual(original.digest, windows.digest)

    def test_fixture_editor_round_trips_unicode(self):
        self.edit("shared/companies", lambda rows: rows[1].update(name="Brenner 供应商"))
        data = Dataset(self.data)
        self.assertEqual(data.index("shared/companies")["BRENNER"]["name"], "Brenner 供应商")

    def test_invalid_money_and_integers(self):
        for value in ("NaN", "Infinity", "-1", "1.001", "1e999", "1e2"):
            with self.subTest(value=value), self.assertRaises(FixtureError):
                money(value)
        for value in ("1.5", "-1", "1e2", "0"):
            with self.subTest(value=value), self.assertRaises(FixtureError):
                integer(value)

    def test_missing_csv_header(self):
        (self.data / "scenarios.csv").write_text("wrong\nvalue\n", encoding="utf-8")
        with self.assertRaisesRegex(FixtureError, "header"):
            Dataset(self.data)
