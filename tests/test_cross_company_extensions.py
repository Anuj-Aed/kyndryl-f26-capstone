"""Registration transport and authenticated supplier helper boundary regressions."""
from datetime import datetime, timezone
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from brenner import admin_api
from brenner.receiver import Receiver
from brenner.integration import snapshot
from portauth_chain.issue_root import issue_root
from portauth_chain.profiles import DEMO_CONTEXT
from portauth_chain.registration import RegistrationError, register_chain, register_fixture_prefixes, _NoRedirect


class RegistrationTests(unittest.TestCase):
    def test_redirect_never_forwards_administrator_key(self):
        self.assertIsNone(_NoRedirect().redirect_request(None, None, 302, '', {}, 'http://elsewhere'))

    def test_fixture_only_tolerates_explicit_invalid_registration(self):
        opener = Mock()
        with patch('portauth_chain.registration.build_opener', return_value=opener):
            for status in (401, 503, 302):
                opener.open.side_effect = HTTPError('http://issuer', status, '', {}, io.BytesIO())
                with self.subTest(status=status), self.assertRaises(RegistrationError):
                    register_chain(['root', 'child'], allow_invalid=True)
            opener.open.side_effect = HTTPError('http://issuer', 400, '', {}, io.BytesIO())
            self.assertIsNone(register_chain(['root', 'child'], allow_invalid=True))

    def test_fixture_registration_stops_after_invalid_prefix(self):
        with patch('portauth_chain.registration.register_chain', side_effect=[{'registered': True}, None]) as call:
            register_fixture_prefixes(['root', 'd1', 'bad-d2', 'd3'])
        self.assertEqual([c.args[0] for c in call.call_args_list], [['root', 'd1'], ['root', 'd1', 'bad-d2']])

    def test_registration_requires_explicit_confirmation_and_bounded_body(self):
        response = Mock(status=201)
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        opener = Mock()
        opener.open.return_value = response
        with patch('portauth_chain.registration.build_opener', return_value=opener):
            for raw in (b'{}', b'{"registered":false}', b'x' * 65537):
                response.read.return_value = raw
                with self.subTest(size=len(raw)), self.assertRaises(RegistrationError):
                    register_chain(['root', 'child'])
            response.read.return_value = b'{"registered":true}'
            self.assertEqual(register_chain(['root', 'child']), {'registered': True})

    def test_audiences_reject_malformed_lists_before_network(self):
        for audiences in ([], [['nested']], ['same', 'same'], ['', 'receiver'], [True]):
            opener = Mock()
            with self.subTest(audiences=audiences), self.assertRaises(ValueError):
                issue_root(DEMO_CONTEXT, datetime.now(timezone.utc), 'http://issuer', 'key', opener,
                           audiences=audiences)
            opener.assert_not_called()


class SupplierAdminTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.receiver = Receiver(Path(self.temp.name) / 'supplier.db', engine_url='http://engine')
        self.seed = dict(namespace='admin-test', po_ref='PO-1', line_id='1', offer_id='Q-049',
                         original_price='50.00', unit_price='52.45', quantity=100,
                         currency='USD', vendor_ref='V-VENDOR', customer_ref='C-CALDWELL')
        self.auth = 'Bearer test-admin-key'
        self.env = patch.dict('os.environ', {'BRENNER_ADMIN_KEY': 'test-admin-key'})
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_every_helper_requires_administrator_authentication(self):
        for route in admin_api.ROUTES:
            for authorization in (None, '', 'Bearer wrong'):
                self.assertEqual(admin_api.handle(self.receiver, route, self.seed, authorization)[0], 401)

    def test_seed_and_observed_payment_cannot_commit_business_actions(self):
        self.assertEqual(admin_api.handle(self.receiver, '/admin/seed', self.seed, self.auth)[0], 201)
        payment = dict(namespace='admin-test', payment_ref='PAY-1', bill_ref='1', amount='5245.00',
                       currency='USD', journal_code='BNK1')
        self.assertEqual(admin_api.handle(self.receiver, '/admin/payment', payment, self.auth)[0], 400)
        self.assertEqual(snapshot(self.receiver.store.path, self.seed)['order_count'], 0)
        self.assertEqual(snapshot(self.receiver.store.path, self.seed)['remittance_count'], 0)
        self.assertEqual(admin_api.handle(self.receiver, '/admin/payment', {**payment, 'accepted': True}, self.auth)[0], 400)

    def test_scope_and_internal_errors_do_not_leak_details(self):
        self.assertEqual(admin_api.handle(self.receiver, '/admin/snapshot', {'namespace': 'missing'}, self.auth)[0], 400)
        with patch('brenner.admin_api.SupplierAdmin', side_effect=RuntimeError('private-secret')):
            status, body = admin_api.handle(self.receiver, '/admin/seed', self.seed, self.auth)
        self.assertEqual(status, 503)
        self.assertNotIn('private-secret', json.dumps(body))
