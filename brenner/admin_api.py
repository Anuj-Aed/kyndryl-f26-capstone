"""Authenticated setup/evidence API; no endpoint can accept or remit an order."""
import hmac
import os
from urllib.parse import quote
from urllib.request import urlopen
import json

from brenner.state import SupplierAdmin
from brenner import integration

ROUTES = {'/admin/seed', '/admin/payment', '/admin/snapshot', '/admin/evidence'}


def handle(receiver, route, body, authorization):
    expected = os.environ.get('BRENNER_ADMIN_KEY', 'brenner-setup-dev-only')
    if not expected or not hmac.compare_digest(authorization or '', 'Bearer ' + expected):
        return 401, {'error': 'unauthorized'}
    if not isinstance(body, dict):
        return 400, {'error': 'invalid_request'}
    path = receiver.store.path
    try:
        admin = SupplierAdmin(path)
        if route == '/admin/seed':
            admin.seed(body)
            return 201, {'seeded': True, 'namespace': body['namespace']}
        if route == '/admin/payment':
            if set(body) != {'namespace', 'payment_ref', 'bill_ref', 'amount', 'currency', 'journal_code'}:
                return 400, {'error': 'invalid_request'}
            admin.record_payment(**body)
            return 200, {'observed': True}
        if set(body) != {'namespace'}:
            return 400, {'error': 'invalid_request'}
        if route == '/admin/snapshot':
            return 200, integration.snapshot(path, body)
        if route == '/admin/evidence':
            def fetch(audit_id):
                with urlopen(receiver.engine_url.rstrip('/') + '/audit/records/' + quote(audit_id, safe=''), timeout=10) as response:
                    return json.load(response)
            return 200, integration.export_evidence(path, body, audit_fetch=fetch)
    except (ValueError, KeyError, TypeError):
        return 400, {'error': 'invalid_request'}
    except Exception:
        return 503, {'error': 'administrative_operation_failed'}
    return 404, {'error': 'not_found'}
