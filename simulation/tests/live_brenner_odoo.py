"""Opt-in native Odoo bypass and ten-request concurrency acceptance.

Requires setup_brenner_odoo.sh and PORTAUTH_BRENNER_URL selecting that Odoo.
This uses a disposable scenario and the privately generated local login.
"""
import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from http.cookiejar import CookieJar
from pathlib import Path
from urllib.request import build_opener, HTTPCookieProcessor
from uuid import uuid4

from portauth_chain.fixtures import build_valid_chain
from portauth_chain.header import encode_chain
from portauth_chain.keys import KEY_NAMES, load_private_jwk
from portauth_chain.profiles import AuthorizationContext
from portauth_chain.registration import register_chain
from simulation.clients import LiveBackend, IntegrationError, http_json, _NoRedirect
from simulation.run import scenario_request
from simulation.seed import prepare
from simulation.validate import Dataset
from simulation import vendor_provider


def require(value, message):
    if not value:
        raise IntegrationError(message)


def main():
    backend = LiveBackend()
    metadata = backend.preflight()
    status, health = http_json(backend.vendor + '/health')
    require(status == 200 and 'odoo_supplier' in health['capabilities'], 'Select the actual supplier Odoo URL')
    request = scenario_request(Dataset(), 'S01', 'odoo-concurrency-' + uuid4().hex[:12])
    binding = prepare(backend, request, metadata['audiences'])
    ctx = AuthorizationContext(binding['po_ref'], str(binding['line_id']), 50, 'USD')
    signers = {n: load_private_jwk(n, os.environ) for n in KEY_NAMES}
    chain = build_valid_chain(signers, ctx, datetime.now(timezone.utc), binding['root'],
                              product_id=binding['substitute_product_id'])[:2]
    register_chain(chain)
    body = backend.bridge.vendor_request('accept', binding, request['offer'], chain)
    native = vendor_provider._call('/admin/evidence', {'namespace': binding['namespace']})
    order_id = native['odoo']['sale_order_id']
    status, _ = http_json(backend.vendor + '/admin/snapshot', {'namespace': binding['namespace']})
    require(status == 401, 'Supplier setup API allowed an unauthenticated read')
    status, _ = http_json(backend.vendor + '/order/accept', body)
    require(status == 403, 'Supplier business API accepted a missing chain')

    # Authenticate through Odoo's actual web client RPC and try to bypass the
    # receiver, including a forged context flag. Credentials never enter logs.
    login = json.loads(Path('.portauth/brenner-odoo-login.json').read_text())
    opener = build_opener(_NoRedirect(), HTTPCookieProcessor(CookieJar())).open
    status, session = http_json(backend.vendor + '/web/session/authenticate',
        {'jsonrpc': '2.0', 'params': {'db': login['database'], 'login': login['login'],
                                    'password': login['password']}}, opener=opener)
    require(status == 200 and isinstance(session.get('result'), dict) and session['result'].get('uid'), 'Local Odoo login failed')
    for method, args in [('action_confirm', [[order_id]]),
                         ('write', [[order_id], {'state': 'sale'}]),
                         ('write', [[order_id], {'brenner_scenario_id': False}])]:
        status, result = http_json(backend.vendor + '/web/dataset/call_kw/sale.order/' + method,
            {'jsonrpc':'2.0','params':{'model':'sale.order','method':method,'args':args,
                                     'kwargs':{'context':{'portauth_authorized':True}}}}, opener=opener)
        require(status == 200 and result.get('error', {}).get('data', {}).get('name') == 'odoo.exceptions.AccessError',
                'Native Odoo RPC bypass was not rejected')
    before = vendor_provider.snapshot(binding)
    require(before['order_count'] == 0, 'Bypass attempt confirmed the sales order')
    print('Native Odoo RPC bypasses and missing authentication: PASS', flush=True)

    key = 'concurrent:' + uuid4().hex
    def send(_):
        return http_json(backend.vendor + '/order/accept', body,
                        {'X-PortAuth-Chain':encode_chain(chain), 'Idempotency-Key':key}, timeout=45)
    with ThreadPoolExecutor(max_workers=10) as pool:
        replies = list(pool.map(send, range(10)))
    require(all(status == 200 and value.get('outcome') == 'committed' for status,value in replies),
            'Concurrent acceptance returned an uncertain outcome')
    require(len({value['decision_id'] for _,value in replies}) == 1, 'Concurrent acceptance produced multiple receipt IDs')
    native = vendor_provider._call('/admin/evidence', {'namespace': binding['namespace']})
    require(native['odoo']['sale_order_state'] == 'sale', 'Real sales order was not confirmed')
    require(len(native['supplier_attempts']) == 10 and len(native['decisions']) == 1, 'Native attempt/decision counts disagree')
    require(vendor_provider.snapshot(binding)['order_count'] == 1, 'Concurrency duplicated a supplier order')
    print('Ten concurrent HTTP requests: one confirmed Odoo order, one receipt, ten native attempts: PASS')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
