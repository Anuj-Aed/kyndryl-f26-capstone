import unittest
from unittest.mock import Mock

from scripts.benchmark_authorization import measure_call, run_case, summarize


class BenchmarkTests(unittest.TestCase):
    def test_verifier_interval_is_subtracted(self):
        clock = iter([1000, 1100, 5100, 5500]).__next__
        sample = measure_call(dict(credentials="a.b.c", presenter_id="agent:test",
                                   operation="vendor_bill:post", resource="/bills/1"), clock=clock)
        self.assertEqual(sample, {"total_ns": 4500, "verifier_ns": 4000, "guard_ns": 500})

    def test_statistics_and_nearest_rank_p95(self):
        stats = summarize([n * 1_000_000 for n in range(1, 101)])
        self.assertEqual(stats, dict(count=100, average_ms=50.5, median_ms=50.5,
                                     p95_ms=95.0, maximum_ms=100.0, minimum_ms=1.0,
                                     passed=False))
        self.assertTrue(summarize([50_000_000] * 100)["passed"])
        self.assertFalse(summarize([1] * 99 + [50_000_001])["passed"])

    def test_invalid_samples_are_rejected(self):
        for samples in ([], [-1], [1.5]):
            with self.subTest(samples=samples), self.assertRaises(ValueError):
                summarize(samples)
        for calls, warmup in ((99, 20), (100, -1)):
            with self.subTest(calls=calls, warmup=warmup), self.assertRaises(ValueError):
                run_case({}, calls=calls, warmup=warmup)

    def test_warmups_not_recorded(self):
        ticks = Mock(side_effect=iter(range(0, 100_000, 100)))
        case = run_case(dict(credentials=["root", "child"], presenter_id="agent:test",
                             operation="vendor_bill:post", resource="/bills/1"),
                        calls=100, warmup=2, clock=ticks)
        self.assertEqual(len(case["samples"]), 100)
        self.assertEqual(case["statistics"]["count"], 100)
        self.assertEqual(ticks.call_count, (100 + 2) * 4)
        self.assertTrue(all(s["total_ns"] == 300 and s["verifier_ns"] == 100
                            and s["guard_ns"] == 200 for s in case["samples"]))


if __name__ == "__main__":
    unittest.main()
