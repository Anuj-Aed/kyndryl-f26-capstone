import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from portauth_chain.fixtures import build_valid_chain
from portauth_chain.keys import KEY_NAMES, generate_private_jwk, kid_for
from portauth_chain.profiles import DEMO_CONTEXT
from portauth_chain.authorization import AuthorizationResult
from scripts.benchmark_live_authorization import load_chain, run_case, summarize, workloads


class LiveBenchmarkTests(unittest.TestCase):
    def chain(self):
        signers = {name: generate_private_jwk(kid_for(name)) for name in KEY_NAMES}
        return build_valid_chain(signers, DEMO_CONTEXT, datetime.now(timezone.utc), bill_id="42")

    def test_load_and_build_required_live_workloads(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "chain.json"
            path.write_text(json.dumps({"credentials": self.chain()}), encoding="utf-8")
            cases = workloads(load_chain(path))
        self.assertEqual({name: len(value["credentials"]) if isinstance(value["credentials"], list) else 1
                          for name, value in cases.items()},
                         {"single": 1, "two_delegations": 3, "delegated_chain": 4})
        self.assertEqual(cases["two_delegations"]["context"]["billId"], "42")
        self.assertEqual(cases["delegated_chain"]["context"]["journalCode"], "BNK1")

    def test_live_case_times_the_real_authorize_boundary(self):
        ticks = iter([0, 1_000_000, 2_000_000, 5_000_000]).__next__
        allowed = AuthorizationResult(True, "audit-1")
        with patch("scripts.benchmark_live_authorization.authorize", return_value=allowed) as call:
            result = run_case(workloads(self.chain())["single"], engine_url="http://engine", calls=1,
                              warmup=1, clock=ticks)
        self.assertEqual(result["samples_ns"], [3_000_000])
        self.assertEqual(call.call_count, 2)
        self.assertEqual(result["statistics"]["median_ms"], 3.0)

    def test_summary_requires_samples(self):
        with self.assertRaises(ValueError):
            summarize([])


if __name__ == "__main__":
    unittest.main()
