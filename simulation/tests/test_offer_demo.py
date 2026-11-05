import io
import json
import tempfile
import unittest
from pathlib import Path

from simulation.clients import ActionResult, IntegrationError
from simulation.events import Events
from simulation.offer_demo import run_offer_demo
from simulation.tests.support import ServiceDouble
from simulation.validate import Dataset


class OfferBackend(ServiceDouble):
    def __init__(self):
        super().__init__()
        self.checks = []
        self.deny_supplier = False
        self.fail_commit = False

    def check_offer(self, receiver, binding, proposal, chain, key):
        self.checks.append(receiver)
        assert not self.calls, 'Business writes happened before both previews'
        reason = 'untrusted_issuer' if self.deny_supplier and receiver == 'Brenner' else self._reason(
            'amend' if receiver == 'Odoo' else 'accept', binding, proposal, chain)
        return ActionResult('DENY' if reason else 'PERMIT', reason, 'preview-' + receiver,
                            'audit-' + receiver, 'denied' if reason else 'checked')

    def perform(self, checkpoint, *args):
        assert self.checks == ['Odoo', 'Brenner'], 'Both companies must be checked first'
        if self.fail_commit and checkpoint == 'accept':
            raise IntegrationError('Supplier save unavailable; outcome uncertain.')
        return super().perform(checkpoint, *args)


class OfferDemoTests(unittest.TestCase):
    def run_case(self, scenario='S01', backend=None, *, verify=lambda *_: None, human_decision='approve'):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name)
        events = Events(path, io.StringIO())
        self.addCleanup(events.close)
        backend = backend or OfferBackend()
        stages = []
        class Control:
            def wait(_, **step):
                stages.append(step['kind'])
                if step['kind'] == 'offer':
                    self.assertTrue(backend.bindings, 'Agent must already have a credential before the offer')
                    self.assertFalse(backend.calls)
                if step['kind'] in {'check', 'scope', 'acceptance'}:
                    self.assertFalse(backend.calls)
                if step['kind'] == 'business_decision':
                    return human_decision
        code = run_offer_demo(Dataset(), scenario, path, backend, events, backend.environ, Control(), verify=verify)
        return code, json.loads((path / 'offer-result.json').read_text()), backend, stages, events.stream.getvalue()

    def test_launch_precedes_offer_and_both_checks_precede_any_order_update(self):
        code, result, backend, stages, _ = self.run_case()
        self.assertEqual(code, 0)
        self.assertEqual(result['state'], 'complete')
        self.assertLess(stages.index('launch'), stages.index('offer'))
        self.assertEqual(backend.checks, ['Odoo', 'Brenner'])
        self.assertEqual([c['checkpoint'] for c in backend.calls], ['amend', 'accept'])
        state = next(iter(backend.states.values()))
        self.assertEqual((state['order_count'], state['payment_count'], state['posted_bill_count']), (1, 0, 0))

    def test_out_of_scope_offer_is_declined_before_either_company_is_called(self):
        code, result, backend, _, text = self.run_case('S02')
        self.assertEqual(code, 0)
        self.assertEqual(result['state'], 'declined_by_agent')
        self.assertFalse(backend.checks)
        self.assertFalse(backend.calls)
        self.assertIn('7.8%', text)

    def test_human_can_reject_after_company_checks_but_before_writes(self):
        code, result, backend, stages, text = self.run_case(human_decision='reject')
        self.assertEqual(code, 0)
        self.assertEqual(result['state'], 'declined_by_human')
        self.assertIn('business_decision', stages)
        self.assertEqual(backend.checks, ['Odoo', 'Brenner'])
        self.assertFalse(backend.calls)
        self.assertIn('human business approver declined', text)

    def test_supplier_denial_after_buyer_preview_leaves_both_orders_unchanged(self):
        backend = OfferBackend(); backend.deny_supplier = True
        code, result, backend, _, _ = self.run_case(backend=backend)
        self.assertEqual(code, 1)  # S01's expected success did not happen.
        self.assertFalse(backend.calls)
        state = next(iter(backend.states.values()))
        self.assertEqual((state['po_unit_price'], state['order_count']), ('50.00', 0))

    def test_invalid_credentials_cannot_reach_the_save_step(self):
        for case in ('S03', 'S07'):
            with self.subTest(case=case):
                code, result, backend, stages, _ = self.run_case(case)
                self.assertEqual(code, 0)
                self.assertEqual(result['state'], 'rejected_by_company')
                self.assertFalse(backend.calls)
                self.assertNotIn('commit', stages)

    def test_partial_save_is_reported_for_attention_without_claiming_success(self):
        backend = OfferBackend(); backend.fail_commit = True
        code, result, backend, _, text = self.run_case(backend=backend)
        self.assertEqual(code, 1)
        self.assertEqual(result['state'], 'needs_attention')
        self.assertNotIn('Both company saves succeeded', text)
        self.assertEqual(next(iter(backend.states.values()))['po_unit_price'], '52.45')

    def test_audit_verification_failure_never_passes_the_workflow(self):
        def fail(*_):
            raise IntegrationError('Signed audit verification failed.')
        code, result, _, _, _ = self.run_case(verify=fail)
        self.assertEqual(code, 1)
        self.assertEqual(result['state'], 'needs_attention')
