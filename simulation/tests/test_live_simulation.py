"""Explicit live acceptance entry point, not an offline test or skipped test.

Run: python3 -m simulation.tests.test_live_simulation
Requires the completed WBS stack and PORTAUTH_SIMULATION_BRIDGE.
"""

from simulation.run import main


if __name__ == "__main__":
    raise SystemExit(main(["--suite", "full"]))
