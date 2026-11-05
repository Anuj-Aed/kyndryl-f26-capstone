"""Automatic acceptance of the offer walkthrough against real company services.

The test presenter releases stages automatically; the application's PortAuth
checks, clocks, writes and signed-audit verification are unchanged.
"""
import argparse
import json
import os
from pathlib import Path
from uuid import uuid4

from simulation.clients import LiveBackend
from simulation.events import Events, private_json
from simulation.offer_demo import run_offer_demo
from simulation.validate import Dataset


class TestPresenter:
    def wait(self, **step):
        print('ACCEPTANCE STEP: ' + step['label'], flush=True)
        return 'approve' if 'approve' in (step.get('choices') or ()) else 'run'


def run_suite(directory):
    directory.mkdir(parents=True, mode=0o700)
    results = []
    for scenario in ('S01', 'S02', 'S03', 'S07'):
        case = directory / (directory.name + '-' + scenario)
        case.mkdir(mode=0o700)
        events = Events(case)
        try:
            code = run_offer_demo(Dataset(), scenario, case, LiveBackend(), events, os.environ, TestPresenter())
        finally:
            events.close()
        result = json.loads((case / 'offer-result.json').read_text())
        if code == 0 and scenario == 'S01':
            from scripts.verify_live_run import verify_run
            failures = verify_run(case, environ=os.environ)
            if failures:
                code = 1
                print('FAIL: independent offer-write audit/state verification', flush=True)
        results.append({'scenario': scenario, 'passed': code == 0, 'state': result['state']})
        print(scenario + ': ' + ('PASS' if code == 0 else 'FAIL') + ' (' + result['state'] + ')', flush=True)
    private_json(directory / 'acceptance-summary.json', results)
    passed = sum(row['passed'] for row in results)
    print(f'Offer-driven acceptance: {passed}/4 passed', flush=True)
    return 0 if passed == 4 else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=Path('.portauth/offer-acceptance') / uuid4().hex)
    args = parser.parse_args(argv)
    return run_suite(args.output)


if __name__ == '__main__':
    raise SystemExit(main())
