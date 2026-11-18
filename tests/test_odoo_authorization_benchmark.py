import unittest
from unittest.mock import patch

from scripts.benchmark_odoo_authorization import measure_case, summarize


class OdooAuthorizationBenchmarkTests(unittest.TestCase):
    def test_summary_keeps_signed_added_latency(self):
        result = summarize([-1_000_000, 1_000_000, 2_000_000])
        self.assertEqual(result["minimum_ms"], -1.0)
        self.assertEqual(result["maximum_ms"], 2.0)

    def test_measurement_pairs_baseline_and_protected_request(self):
        ticks = iter([0, 2_000_000, 3_000_000, 8_000_000]).__next__
        with patch("scripts.benchmark_odoo_authorization.baseline_call"), \
                patch("scripts.benchmark_odoo_authorization.execute",
                      return_value=(200, {"status": "PERMIT"})):
            result = measure_case(
                "coordinator", "amend", {"namespace": "n"}, {}, ["root"], "single",
                calls=1, warmup=0, environ={}, clock=ticks)
        self.assertEqual(result["baseline"]["median_ms"], 2.0)
        self.assertEqual(result["protected"]["median_ms"], 5.0)
        self.assertEqual(result["added"]["median_ms"], 3.0)


if __name__ == "__main__":
    unittest.main()
