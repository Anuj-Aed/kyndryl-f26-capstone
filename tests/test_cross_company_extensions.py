"""Registration transport and authenticated supplier helper boundary regressions."""
from datetime import datetime, timezone
import io
import json
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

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
