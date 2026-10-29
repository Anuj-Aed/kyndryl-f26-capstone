"""Run offline fixture contracts quickly; this is not live-stack acceptance."""

from __future__ import annotations

import sys
import time
import unittest

from simulation.validate import Dataset
from simulation.tests import test_fixtures as simulation_fixture_tests
from tests import test_fixtures as credential_fixture_tests

MAX_SECONDS = 30


def main() -> int:
    started = time.monotonic()
    data = Dataset()
    suite = unittest.TestSuite()
    suite.addTests(unittest.defaultTestLoader.loadTestsFromModule(credential_fixture_tests))
    suite.addTests(unittest.defaultTestLoader.loadTestsFromModule(simulation_fixture_tests))
    result = unittest.TextTestRunner(verbosity=1).run(suite)

    elapsed = time.monotonic() - started
    if not result.wasSuccessful():
        return 1
    if elapsed > MAX_SECONDS:
        print(f"Fast fixture smoke exceeded {MAX_SECONDS} seconds ({elapsed:.2f}s).", file=sys.stderr)
        return 1
    print(
        f"PASS: {len(data.scenarios)} simulation scenarios and credential/denial fixtures "
        f"validated offline in {elapsed:.2f}s (not live acceptance)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
