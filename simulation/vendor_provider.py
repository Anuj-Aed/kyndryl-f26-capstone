"""Production Brenner provider: authenticated setup/state/evidence and registered roots."""
from datetime import datetime, timezone
import os
from urllib.parse import quote
from uuid import uuid4

from portauth_chain.issue_root import issue_root
from portauth_chain.keys import generate_private_jwk
from portauth_chain.profiles import AGENTS, AuthorizationContext, BUYER_ISSUER_ID, OPERATIONS
from portauth_chain.registration import register_chain as _register
from portauth_chain.tokens import decode_unverified, sign
from simulation import finance_provider
from simulation.clients import IntegrationError, http_json

CAPABILITIES = ['isolated_seed', 'multi_audience_root', 'supplier_receiver', 'native_evidence', 'state_snapshot']


def _call(path, body=None, *, service='receiver', admin=True):
    names = {'receiver': ('PORTAUTH_BRENNER_URL', 'http://127.0.0.1:8070'),
             'engine': ('PORTAUTH_BRENNER_ENGINE_URL', 'http://127.0.0.1:3400'),
             'issuer': ('PORTAUTH_ISSUER_URL', 'http://127.0.0.1:3100')}
    variable, default = names[service]
    headers = {}
    if admin:
        headers['Authorization'] = 'Bearer ' + os.environ.get(
            'BRENNER_ENGINE_ADMIN_KEY' if service == 'engine' else 'BRENNER_ADMIN_KEY',
            'brenner-admin-dev-only' if service == 'engine' else 'brenner-setup-dev-only')
    try:
        status, result = http_json(os.environ.get(variable, default).rstrip('/') + path, body, headers, timeout=10)
    except Exception:
        raise IntegrationError(f'Vendor {service} request unavailable') from None
    if status not in (200, 201) or not isinstance(result, dict):
        raise IntegrationError(f'Vendor {service} {path.split("/")[-1]} failed (HTTP {status})')
    return result


def preflight():
    issuer = _call('/integration/capabilities', service='issuer', admin=False)
    engine = _call('/health', service='engine', admin=False)
    receiver = _call('/health', admin=False)
    if not {'multi_audience_root', 'registered_delegations'} <= set(issuer.get('capabilities', [])):
        raise IntegrationError('Issuer lacks registered multi-audience delegation support')
    if (engine.get('extensionVersion') != '1' or engine.get('revocationFailureMode') != 'closed'
            or engine.get('audience') != 'http://brenner-engine:3200'
            or engine.get('requiredRootIssuer') != BUYER_ISSUER_ID
            or issuer.get('sourceRevision') != engine.get('sourceRevision')
            or not isinstance(engine.get('sourceRevision'), str)):
        raise IntegrationError('Brenner engine revision, audience or strict revocation support is unavailable')
    if not {'supplier_receiver', 'native_evidence', 'state_snapshot', 'isolated_seed'} <= set(receiver.get('capabilities', [])):
        raise IntegrationError('Brenner receiver helpers unavailable')
    trust = _call('/admin/issuers', service='engine')
    required = {BUYER_ISSUER_ID, AGENTS['coordinator'], AGENTS['procurement'], AGENTS['ap']}
    rows = {r.get('issuer_id'): r for r in trust.get('issuers', []) if r.get('active') is True}
    if set(rows) != required or any(not set(OPERATIONS) <= set(rows[i]['trusted_for_permissions']) for i in required):
        raise IntegrationError('Brenner trusted issuer configuration is incomplete')
    for issuer_id in required - {BUYER_ISSUER_ID}:
        expected = 'http://portauth-issuer:3100/credentials/delegations/' + quote(issuer_id, safe='') + '/introspect'
        if rows[issuer_id].get('metadata', {}).get('introspectionUrl') != expected:
            raise IntegrationError('Brenner delegated introspection configuration is incomplete')
    return {'capabilities': CAPABILITIES, 'audience': engine['audience'],
            'versions': {'portauth': engine['sourceRevision'], 'capstone_portauth_extension': '1', 'brenner': receiver['extensionVersion']}}


def prepare(request, buyer_binding, audiences, root_credential=None):
    order, offer = request['order'], request['offer']
    ctx = AuthorizationContext(buyer_binding['po_ref'], str(buyer_binding['line_id']),
                               float(order['original_unit_price']), order['currency'])
    root = root_credential or issue_root(
        ctx, datetime.now(timezone.utc), os.environ.get('PORTAUTH_ISSUER_URL', 'http://127.0.0.1:3100'),
        os.environ.get('PORTAUTH_ISSUER_KEY', 'dev-issuer-key-change-me'), audiences=audiences)['credential']
    seed = {'namespace': request['namespace'], 'po_ref': buyer_binding['po_ref'],
            'line_id': str(buyer_binding['line_id']), 'offer_id': offer['offer_id'],
            'buyer_product_id': str(buyer_binding['substitute_product_id']),
            'original_price': order['original_unit_price'], 'unit_price': offer['unit_price'],
            'quantity': int(order['quantity']), 'currency': order['currency'],
            'vendor_ref': 'V-VENDOR', 'customer_ref': offer['customer_ref']}
    _call('/admin/seed', seed)
    binding = {'namespace': request['namespace'], 'root': root, 'brenner_offer_id': offer['offer_id']}
    if request['scenario']['credential_case'] == 'unknown_issuer':
        claims = decode_unverified(root)
        claims.update(iss='http://unknown-issuer.invalid', jti='urn:uuid:' + str(uuid4()))
        binding['unknown_root'] = sign(claims, generate_private_jwk('unknown-fixture-key'))
    return binding


def register_chain(chain):
    return _register(chain)


def vendor_request(action, binding, proposal, chain):
    from portauth_chain.values import supplier_request
    if action not in {'accept', 'remit'}:
        raise IntegrationError('Unknown vendor action')
    actual = dict(binding)
    if action == 'remit':
        # This authenticated read proves actual reconciliation and native commit;
        # neither the proposal nor an authorization permit provides payment IDs.
        observed = finance_provider._call('observed_payment', {'namespace': binding['namespace']})
        if not isinstance(observed, dict) or observed.get('committed') is not True:
            raise IntegrationError('No committed Odoo payment was observed')
        payment = {k: observed[k] for k in ('payment_ref', 'bill_ref', 'amount', 'currency', 'journal_code')}
        _call('/admin/payment', {'namespace': binding['namespace'], **payment})
        actual.update(brenner_payment_ref=payment['payment_ref'], brenner_bill_ref=payment['bill_ref'])
    return supplier_request(action, actual)


def resolve_action(action, binding, key, http_status, body):
    native = _call('/admin/evidence', {'namespace': binding['namespace']})
    matches = [d for d in native['decisions'] if d['idempotency_key'] == key and d.get('action') == action]
    if not matches:
        return {'outcome': 'pending'}
    if len(matches) != 1:
        raise IntegrationError('Ambiguous supplier evidence')
    result = matches[0]
    if ((http_status in (200, 201)) != (result['status'] == 'PERMIT')
            or (isinstance(body, dict) and any(k in body and body[k] != result[k]
                for k in ('status', 'constraint', 'decision_id', 'audit_record_id', 'outcome')))):
        raise IntegrationError('Supplier HTTP response disagrees with native evidence')
    return result


def snapshot(binding):
    return _call('/admin/snapshot', {'namespace': binding['namespace']})


def export_evidence(binding, actions):
    native = _call('/admin/evidence', {'namespace': binding['namespace']})
    wanted = {(a['idempotency_key'], a['action']) for a in actions if a['receiver'] == 'Brenner'}
    if len(wanted) != len(actions):
        raise IntegrationError('Invalid supplier evidence queries')
    native['decisions'] = [d for d in native['decisions'] if (d['idempotency_key'], d.get('action')) in wanted]
    return native
