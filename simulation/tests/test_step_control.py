import io
import json
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from simulation.events import Events
from simulation.run import run
from simulation.step_control import StepControl, DemoStopped
from simulation.tests.provider_support import install_bill_profile_double
from simulation.tests.support import ServiceDouble
from simulation.validate import Dataset
from simulation.watch import start


def until(predicate, timeout=5):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        value = predicate()
        if value:
            return value
        threading.Event().wait(0.005)
    raise AssertionError('Timed out waiting for the controlled runner')


class StepControlTests(unittest.TestCase):
    def setUp(self):
        install_bill_profile_double(self)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.events = Events(self.path, io.StringIO())
        self.addCleanup(self.events.close)
        self.control = StepControl(self.events)
        self.workers = []
        self.addCleanup(self.stop_workers)

    def stop_workers(self):
        self.control.finish(130)
        for worker in self.workers:
            worker.join(timeout=3)

    def waiting(self, after=None):
        def ready():
            state = self.control.snapshot()
            return state if state['phase'] == 'waiting' and state['step']['id'] != after else None
        return until(ready)

    def worker(self, target):
        thread = threading.Thread(target=target, daemon=True)
        self.workers.append(thread)
        thread.start()
        return thread

    def waiting_action(self):
        done = threading.Event()
        def target():
            try:
                self.control.wait(scenario='S01', role='Caldwell / AP', label='Post bill',
                                  message='Submit the protected bill', kind='action', receiver='Odoo')
                done.set()
            except DemoStopped:
                pass
        self.worker(target)
        return self.waiting(), done

    def start_http(self, control=True):
        server = start(self.path, 0, step_control=self.control if control else None)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f'http://127.0.0.1:{server.server_port}'

    def post(self, base, payload, *, origin=None, content_type='application/json', host=None):
        headers = {'Content-Type': content_type}
        if origin is not False:
            headers['Origin'] = base if origin is None else origin
        if host:
            headers['Host'] = host
        req = Request(base + '/control/next', data=json.dumps(payload).encode(), headers=headers, method='POST')
        try:
            with urlopen(req, timeout=3) as response:
                return response.status, json.load(response)
        except HTTPError as exc:
            try:
                return exc.code, json.load(exc)
            finally:
                exc.close()

    def start_run(self, selected):
        backend = ServiceDouble()
        result = []
        def target():
            try:
                code = run(Dataset(), selected, self.path, backend, self.events, backend.environ,
                           step_control=self.control)
                result.append(code)
                self.control.finish(code)
            except DemoStopped:
                pass
        self.worker(target)
        return backend, result

    def test_setup_and_each_business_action_wait_for_a_presenter_click(self):
        backend, result = self.start_run(['S01'])
        first = self.waiting()
        self.assertEqual(first['step']['kind'], 'preflight')
        self.assertEqual(backend.bindings, {})
        self.assertEqual(backend.calls, [])
        previous = None
        kinds = []
        # Preflight, offer review, setup, delegation, and amendment all pause.
        for kind in ('preflight', 'scenario', 'setup', 'delegation', 'action'):
            state = self.waiting(previous)
            self.assertEqual(state['step']['kind'], kind)
            kinds.append(kind)
            if kind in ('preflight', 'scenario', 'setup'):
                self.assertFalse(backend.bindings)
            self.assertFalse(backend.calls)
            previous = state['step']['id']
            self.assertEqual(self.control.continue_step(previous), 200)
        next_step = self.waiting(previous)
        self.assertEqual([call['checkpoint'] for call in backend.calls], ['amend'])
        self.assertEqual(self.control.continue_step(previous), 409)
        self.assertEqual(self.control.snapshot()['step']['id'], next_step['step']['id'])
        self.drain(result)
        self.assertEqual(result, [0])
        self.assertEqual([call['checkpoint'] for call in backend.calls], ['amend', 'accept', 'post', 'pay', 'remit'])
        recorded = json.loads((self.path / 'manifest.json').read_text())
        self.assertEqual(recorded['execution_mode'], 'step_by_step')

    def drain(self, result):
        previous = None
        kinds = []
        for _ in range(150):
            state = until(lambda: self.control.snapshot() if result or self.control.snapshot()['phase'] == 'waiting' else None)
            if result:
                return kinds
            step = state['step']
            self.assertNotEqual(step['id'], previous)
            kinds.append(step['kind'])
            previous = step['id']
            self.assertEqual(self.control.continue_step(previous), 200)
            until(lambda: result or self.control.snapshot()['phase'] != 'waiting'
                  or self.control.snapshot()['step']['id'] != previous)
        self.fail('Too many guided steps')

    def test_all_eight_scenarios_keep_their_existing_results_in_manual_mode(self):
        backend, result = self.start_run(list(Dataset().scenarios))
        kinds = self.drain(result)
        self.assertEqual(result, [0], self.events.stream.getvalue())
        summary = json.loads((self.path / 'summary.json').read_text())
        self.assertEqual(summary['passed'], 8)
        self.assertIn('fixture', kinds)
        self.assertEqual(kinds.count('evidence'), 8)
        self.assertEqual(len(backend.bindings), 8)

    def test_duplicate_and_future_clicks_are_not_queued(self):
        state, done = self.waiting_action()
        self.assertFalse(done.is_set())
        self.assertEqual(self.control.continue_step('future-step'), 409)
        self.assertFalse(done.is_set())
        step_id = state['step']['id']
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = list(pool.map(self.control.continue_step, [step_id, step_id]))
        self.assertEqual(sorted(replies), [200, 409])
        self.assertTrue(done.wait(1))
        self.assertEqual(self.control.continue_step(step_id), 409)

    def test_demo_control_only_continues_steps_not_business_approval(self):
        result = []
        def target():
            result.append(self.control.wait(scenario='S01', role='Approver', label='Review',
                                            message='The agent may proceed after permission checks.', kind='commit'))
        self.worker(target)
        state = self.waiting()
        self.assertNotIn('choices', state['step'])
        self.assertEqual(self.control.continue_step(state['step']['id']), 200)
        self.workers[-1].join(timeout=1)
        self.assertEqual(result, [True])
        events = (self.path / 'events.jsonl').read_text()
        self.assertIn('"status": "CONTINUED"', events)
        self.assertNotIn('Human decision', events)

    def test_finishing_releases_a_waiter_without_running_its_action(self):
        state, done = self.waiting_action()
        self.control.finish(130)
        self.workers[-1].join(timeout=1)
        self.assertFalse(self.workers[-1].is_alive())
        self.assertFalse(done.is_set())
        self.assertEqual(self.control.snapshot()['phase'], 'stopped')
        self.assertEqual(self.control.continue_step(state['step']['id']), 410)

    def test_http_requires_same_origin_and_control_token_before_releasing(self):
        state, done = self.waiting_action()
        base = self.start_http()
        with urlopen(base + '/control', timeout=3) as response:
            actual = json.load(response)
        payload = {'step_id': state['step']['id'], 'token': actual['token']}
        self.assertEqual(self.post(base, payload, origin=False)[0], 403)
        self.assertEqual(self.post(base, payload, origin='http://evil.example')[0], 403)
        self.assertEqual(self.post(base, payload, host='evil.example')[0], 403)
        self.assertEqual(self.post(base, {**payload, 'token':'wrong'})[0], 403)
        self.assertEqual(self.post(base, payload, content_type='text/plain')[0], 400)
        self.assertEqual(self.post(base, {'token':actual['token']})[0], 400)
        self.assertEqual(self.post(base, {**payload, 'decision':'approve'})[0], 400)
        self.assertEqual(self.post(base, {**payload, 'decision':'reject'})[0], 400)
        self.assertFalse(done.is_set())
        self.assertEqual(self.post(base, payload)[0], 200)
        self.assertTrue(done.wait(1))
        self.assertEqual(self.post(base, payload)[0], 409)
        self.assertNotIn(actual['token'], (self.path / 'events.jsonl').read_text())

    def test_read_only_timelines_cannot_release_steps(self):
        base = self.start_http(control=False)
        with urlopen(base + '/control', timeout=3) as response:
            self.assertEqual(json.load(response), {'mode':'automatic'})
        self.assertEqual(self.post(base, {'step_id':'x','token':'x'})[0], 404)

    def test_a_rebound_host_cannot_read_the_control_nonce(self):
        base = self.start_http()
        req = Request(base + '/control', headers={'Host':'evil.example'})
        with self.assertRaises(HTTPError) as raised:
            urlopen(req, timeout=3)
        try:
            self.assertEqual(raised.exception.code, 403)
        finally:
            raised.exception.close()

    def test_explicit_https_origin_can_control_through_a_reverse_proxy(self):
        state, done = self.waiting_action()
        public = 'https://demo.example.test'
        server = start(self.path, 0, step_control=self.control, public_origin=public)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        local = f'http://127.0.0.1:{server.server_port}'
        request = Request(local + '/control', headers={'Host': 'demo.example.test'})
        with urlopen(request, timeout=3) as response:
            actual = json.load(response)
        payload = {'step_id': state['step']['id'], 'token': actual['token']}
        self.assertEqual(self.post(local, payload, origin=public, host='demo.example.test')[0], 200)
        self.assertTrue(done.wait(1))

    def test_public_origin_must_be_an_exact_https_origin(self):
        for value in ('http://demo.example.test', 'https://demo.example.test/path',
                      'https://user@demo.example.test', 'https://demo.example.test/'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                start(self.path, 0, step_control=self.control, public_origin=value)
