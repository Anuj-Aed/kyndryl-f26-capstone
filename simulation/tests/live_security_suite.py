"""Real two-receiver revocation and registry-failure acceptance checks.

Run only against the isolated development stack: this deliberately stops the
issuer briefly and temporarily changes trusted introspection metadata. All
metadata and service state are restored in finally blocks; JWTs never leave the
private run directory. No authorization result is stubbed at either receiver.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time
from urllib.parse import quote
from urllib.request import Request, build_opener
from uuid import uuid4
from datetime import datetime, timezone

from portauth_chain.fixtures import build_valid_chain
from portauth_chain.header import encode_chain
from portauth_chain.keys import KEY_NAMES, load_private_jwk
from portauth_chain.profiles import AuthorizationContext, BUYER_ISSUER_ID, AGENTS
from portauth_chain.registration import register_chain
from portauth_chain.tokens import decode_unverified, sign
from scripts.verify_live_run import _check_audit
from simulation import seed, evidence_provider, vendor_provider
from simulation.clients import LiveBackend, IntegrationError, http_json, _NoRedirect
from simulation.events import private_json
from simulation.run import scenario_request
from simulation.task import checked_snapshot, SNAPSHOT_FIELDS
from simulation.validate import Dataset


def require(condition, message):
    if not condition:
        raise IntegrationError(message)


def compose(*args):
    subprocess.run(['docker', 'compose', '--profile', 'guard-demo', '--profile', 'brenner', *args],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90)


def registry(path, body, *, authenticated=True):
    headers = {'Authorization': 'Bearer ' + os.environ.get('PORTAUTH_ISSUER_KEY', 'dev-issuer-key-change-me')} if authenticated else {}
    return http_json(os.environ.get('PORTAUTH_ISSUER_URL', 'http://127.0.0.1:3100') + path, body, headers)


def engines():
    return [('Odoo', os.environ.get('PORTAUTH_ENGINE_URL', 'http://127.0.0.1:3200'),
             os.environ.get('PORTAUTH_ENGINE_KEY', 'dev-engine-key-change-me')),
            ('Brenner', os.environ.get('PORTAUTH_BRENNER_ENGINE_URL', 'http://127.0.0.1:3400'),
             os.environ.get('BRENNER_ENGINE_ADMIN_KEY', 'brenner-admin-dev-only'))]


def set_metadata(url, key, metadata):
    req = Request(url + '/admin/issuers/' + quote(BUYER_ISSUER_ID, safe=''),
                  data=json.dumps({'metadata': metadata}).encode(), method='PUT',
                  headers={'Content-Type': 'application/json', 'Authorization': 'Bearer ' + key})
    with build_opener(_NoRedirect()).open(req, timeout=10) as response:
        require(response.status == 200, 'Could not update test introspection metadata')


def wait_issuer():
    for _ in range(30):
        try:
            status, _ = http_json(os.environ.get('PORTAUTH_ISSUER_URL', 'http://127.0.0.1:3100') + '/health', timeout=2)
            if status == 200:
                return
        except IntegrationError:
            pass
        time.sleep(0.5)
    raise IntegrationError('Issuer did not recover after outage check')


def new_case(backend, audiences, namespace):
    request = scenario_request(Dataset(), 'S01', namespace)
    binding = seed.prepare(backend, request, audiences)
    ctx = AuthorizationContext(binding['po_ref'], str(binding['line_id']), 50.0, 'USD')
    signers = {n: load_private_jwk(n, os.environ) for n in KEY_NAMES}
    chain = build_valid_chain(signers, ctx, datetime.now(timezone.utc), binding['root'],
                              bill_id=str(binding['bill_id']),
                              product_id=binding['substitute_product_id'])
    return binding, dict(request['offer']), chain, signers


def assert_refused(backend, binding, proposal, chain, expected, *, unavailable=False):
    before = checked_snapshot(backend, binding)
    rows = []
    for action, receiver, engine in [('amend', 'Odoo', engines()[0][1]), ('accept', 'Brenner', engines()[1][1])]:
        key = 'security:' + hashlib.sha256((binding['namespace'] + receiver).encode()).hexdigest()[:40]
        if receiver == 'Odoo':
            status, body = backend.rpc(binding, 'procurement', 'purchase.order.line', 'write', {
                'ids': [binding['line_id']], 'vals': {'product_id': binding['substitute_product_id'],
                                                    'price_unit': float(proposal['unit_price'])}}, chain, key)
            native = evidence_provider.resolve_action(action, binding, key, status, body)
        else:
            payload = backend.bridge.vendor_request(action, binding, proposal, chain)
            status, body = http_json(backend.vendor + '/order/accept', payload,
                                    {'X-PortAuth-Chain': encode_chain(chain), 'Idempotency-Key': key})
            native = vendor_provider.resolve_action(action, binding, key, status, body)
        require(status == (503 if unavailable and receiver == 'Brenner' else 403),
                receiver + ': wrong refusal status')
        require(native['status'] == ('ERROR' if unavailable and receiver == 'Brenner' else 'DENY')
                and native['constraint'] == expected and native['outcome'] != 'committed',
                receiver + ': wrong native refusal reason')
        require(bool(native['decision_id']) and bool(native['audit_record_id']), receiver + ': missing native evidence')
        # The engine signs a deny even when the receiver classifies the outage
        # as an infrastructure ERROR. Verify that exact engine decision.
        require(_check_audit(engine, {**native, 'status': 'DENY'}, None, time.sleep) is None,
                receiver + ': refusal audit was not independently verified')
        rows.append({'receiver': receiver, 'http_status': status, **native})
    after = checked_snapshot(backend, binding)
    require(all(before[k] == after[k] for k in SNAPSHOT_FIELDS - {'payment_decision_count'}),
            'Refusal changed persisted business state')
    return rows


def run(directory):
    backend = LiveBackend()
    metadata = backend.preflight()
    directory.mkdir(parents=True, mode=0o700)
    records = []
    prefix = 'security-' + uuid4().hex[:12]
    for name in ('unregistered', 'expired_child', 'revoked_root', 'revoked_child',
                 'malformed', 'unavailable', 'issuer_outage'):
        binding, proposal, full_chain, signers = new_case(backend, metadata['audiences'], prefix + '-' + name)
        chain = full_chain[:2]
        expires_at = None
        if name == 'expired_child':
            expired = decode_unverified(chain[1])
            now = int(datetime.now(timezone.utc).timestamp())
            # Registration rejects credentials that are already expired. Register
            # a briefly valid credential, then present those exact signed bytes to
            # both receivers after their validity window closes.
            expires_at = now + 2
            expired.update(iat=now - 30, nbf=now - 30, exp=expires_at)
            chain = [chain[0], sign(expired, signers['coordinator'])]
        if name != 'unregistered':
            registered = chain if name == 'expired_child' else full_chain
            register_chain(registered)
            register_chain(registered)  # Idempotent exact registration.
        if expires_at is not None:
            time.sleep(max(0, expires_at - int(time.time()) + 1))
        if name == 'revoked_root':
            status, body = registry('/credentials/revoke', {'credentialId': decode_unverified(chain[0])['jti']})
            require(status == 200 and body.get('revoked') is True, 'Root revocation failed')
        if name == 'revoked_child':
            child = decode_unverified(chain[1])['jti']
            status, body = registry('/credentials/delegations/revoke', {'credentialId': child})
            require(status == 200 and body.get('revoked') is True, 'Child revocation failed')
            status, _ = registry('/credentials/delegations/register', {'credentials': full_chain})
            require(status == 400, 'Registration reactivated a revoked credential')
            # A descendant must become inactive too, even though not itself revoked.
            token = full_chain[-1]
            path = '/credentials/delegations/' + quote(AGENTS['ap'], safe='') + '/introspect'
            status, body = registry(path, {'credentialId': decode_unverified(token)['jti'],
                                        'credentialHash': hashlib.sha256(token.encode()).hexdigest()}, authenticated=False)
            require(status == 200 and body.get('active') is False, 'Ancestor revocation did not reach descendant')
        expected = 'credential_expired' if name == 'expired_child' else 'credential_revoked'
        saved = []
        probe = None
        stopped = False
        try:
            if name in {'malformed', 'unavailable'}:
                expected = 'tier1_revocation_unavailable'
                probe = prefix + '-probe'
                # A real HTTP server supplies malformed introspection; the real
                # verifier and both business routes remain unchanged.
                code = "require('http').createServer((q,s)=>{s.setHeader('Content-Type','application/json');s.end('{}')}).listen(3111,'0.0.0.0');setTimeout(()=>process.exit(),180000)"
                compose('run', '-d', '--no-deps', '--name', probe, '--entrypoint', 'node', 'portauth-issuer', '-e', code)
                for _, url, key in engines():
                    status, trust = http_json(url + '/admin/issuers', headers={'Authorization': 'Bearer ' + key})
                    require(status == 200, 'Could not read engine trust configuration')
                    original = next(r for r in trust['issuers'] if r['issuer_id'] == BUYER_ISSUER_ID)['metadata']
                    saved.append((url, key, original))
                    set_metadata(url, key, {**(original or {}), 'introspectionUrl':
                                          'http://' + probe + (':3111' if name == 'malformed' else ':3112')})
            if name == 'issuer_outage':
                expected = 'tier1_revocation_unavailable'
                stopped = True
                compose('stop', 'portauth-issuer')
            rows = assert_refused(backend, binding, proposal, chain, expected,
                                  unavailable=name in {'malformed', 'unavailable', 'issuer_outage'})
            records.append({'case': name, 'passed': True, 'decisions': rows})
            print(name + ': PASS (both receivers, signed audits, unchanged state)', flush=True)
        finally:
            cleanup_errors = []
            for url, key, original in reversed(saved):
                try:
                    set_metadata(url, key, original)
                except Exception:
                    cleanup_errors.append('trust metadata')
            if probe:
                try:
                    subprocess.run(['docker', 'rm', '-f', probe], stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, check=True, timeout=30)
                except Exception:
                    cleanup_errors.append('probe container')
            if stopped:
                try:
                    compose('start', 'portauth-issuer')
                    wait_issuer()
                except Exception:
                    cleanup_errors.append('issuer service')
            require(not cleanup_errors, 'Could not restore: ' + ', '.join(cleanup_errors))
    # Forged registration is rejected, and has no side effects or activation.
    binding, _, chain, signers = new_case(backend, metadata['audiences'], prefix + '-registration')
    status, _ = registry('/credentials/delegations/register', {'credentials': chain}, authenticated=False)
    require(status == 401, 'Delegation registration did not require administrator authentication')
    changed = decode_unverified(chain[1]); changed['delegatedFrom'] = 'urn:uuid:' + str(uuid4())
    bad = [chain[0], sign(changed, signers['coordinator'])]
    status, _ = registry('/credentials/delegations/register', {'credentials': bad})
    require(status == 400, 'Broken parent registration was accepted')
    parts = chain[1].split('.')
    parts[-1] = ('A' if parts[-1][0] != 'A' else 'B') + parts[-1][1:]
    status, _ = registry('/credentials/delegations/register', {'credentials': [chain[0], '.'.join(parts)]})
    require(status == 400, 'Forged signature registration was accepted')
    register_chain(chain)
    status, body = registry('/credentials/delegations/' + quote(AGENTS['coordinator'], safe='') + '/introspect',
                            {'credentialId': decode_unverified(chain[1])['jti'], 'credentialHash': '0' * 64}, authenticated=False)
    require(status == 200 and body.get('active') is False, 'Introspection accepted different token bytes')
    changed = decode_unverified(chain[1]); changed['exp'] -= 1
    status, _ = registry('/credentials/delegations/register', {'credentials': [chain[0], sign(changed, signers['coordinator'])]})
    require(status == 400, 'Credential ID was rebound to different token bytes')
    records.append({'case': 'registration_auth_continuity_immutability', 'passed': True})
    backend.preflight()  # Confirms trust/service configuration was restored.
    private_json(directory / 'security-results.json', records)
    print('8/8 security groups passed; original trust and issuer service restored', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=Path('.portauth/security') / uuid4().hex)
    args = parser.parse_args()
    try:
        run(args.output)
    except Exception as exc:
        # Do not print tokens, request bodies, or administrative credentials.
        print('Security acceptance failed: ' + (str(exc) if isinstance(exc, IntegrationError) else type(exc).__name__))
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
