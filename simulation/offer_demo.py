"""Offer-driven purchase walkthrough; legacy finance scenarios keep their own runner."""
from __future__ import annotations

import hashlib
import time
from decimal import Decimal
from datetime import datetime
from zoneinfo import ZoneInfo

from portauth_chain.profiles import d1_claims
from portauth_chain.tokens import decode_unverified
from simulation.buyer.procurement import map_message_to_product
from simulation.clients import IntegrationError
from simulation.events import private_json
from simulation.narration import dollars
from simulation.report import evaluate, write_report
from simulation.seed import prepare
from simulation.task import Task, checked_snapshot

SUPPORTED_SCENARIOS = {'S01', 'S02', 'S03', 'S07'}


def scope_problem(task, *, company_verifies_authority=False):
    """The agent's preliminary check of its own scope, never a receiver permit."""
    try:
        map_message_to_product(task.proposal, task.policy)
    except ValueError:
        return 'The replacement keyboard does not meet this purchase’s product requirements.'
    # The receiving companies always make the live authority decision. For
    # legacy internally minted fixtures only, retain the earlier agent-side
    # budget explanation. A tester-issued grant must reach both verifiers so
    # their native denial is visible and audited.
    if company_verifies_authority:
        return ''
    claims = [decode_unverified(token) for token in task.chain]
    now = time.time()
    if any(now >= c['exp'] or now < c['nbf'] for c in claims):
        return 'My permission is outside its allowed time window.'
    if not {'purchase_order:write_line', 'vendor_order:submit'} <= set(claims[-1]['permissions']):
        return 'My permission does not cover both changing this purchase and submitting it to Brenner.'
    increase = (Decimal(task.proposal['unit_price']) / Decimal(task.order['original_unit_price']) - 1) * 100
    for constraint in claims[-1]['constraints']:
        if constraint.get('type') == 'NumericLimitConstraint' and constraint.get('operator') == 'lte':
            if constraint.get('field') == 'amount' and Decimal(task.proposal['total']) > Decimal(str(constraint['value'])):
                return f"The offer costs {dollars(task.proposal['total'])}, above my {dollars(constraint['value'])} spending limit."
            if constraint.get('field') == 'priceIncreasePct' and increase > Decimal(str(constraint['value'])):
                return f"The requested {increase.normalize():f}% price increase exceeds my {constraint['value']}% limit."
    return ''


def check_key(task, receiver):
    run_id = task.binding['namespace'].rsplit('-', 1)[0]
    suffix = hashlib.sha256(f'{task.binding["namespace"]}:{receiver}'.encode()).hexdigest()[:16]
    return f'offer-check:{run_id}:{receiver.lower()}:{suffix}'


def refusal_explanation(task, reason):
    """Translate native policy reason codes into the purchase context a reviewer sees."""
    if reason == 'vendorRef':
        roots = decode_unverified(task.chain[0])
        constraints = [c for c in roots.get('constraints', []) if c.get('field') == 'vendorRef']
        allowed = constraints[0].get('allowed', []) if len(constraints) == 1 else []
        vendor = 'Brenner' if task.proposal.get('supplier_id') == 'BRENNER' else str(task.proposal.get('supplier_id', 'the offered supplier'))
        scope = ', '.join('Brenner' if item == 'V-VENDOR' else item for item in allowed) or 'the grant’s allowed vendor'
        return f'{vendor} is outside the grant’s allowed vendor scope ({scope} only).'
    if reason == 'amount':
        roots = decode_unverified(task.chain[0])
        limits = [c for c in roots.get('constraints', []) if c.get('field') == 'amount' and c.get('operator') == 'lte']
        if len(limits) == 1:
            return f"The proposed total of {dollars(task.proposal['total'])} exceeds the grant’s {dollars(limits[0]['value'])} order limit."
        return 'The proposed order total is outside the grant’s spending limit.'
    if reason in {'committedAmount', 'CumulativeLimitConstraint'}:
        return 'This purchase would exceed the cumulative total authorized for this credential.'
    if reason == 'priceIncreasePct':
        return 'The offered price increase is outside the grant’s allowed limit.'
    if reason == 'credential_revoked':
        return 'The issued credential has been revoked.'
    if reason == 'credential_expired':
        return 'The issued credential has expired.'
    if reason == 'delegation_widened':
        return 'The presented permission asks for authority beyond its parent credential.'
    if reason == 'untrusted_issuer':
        return 'The receiving company does not trust the credential issuer.'
    if reason == 'constraint_failed':
        return 'The offer does not meet one or more restrictions in the issued grant.'
    return f'The authorization check failed ({reason}).'


def verify_checks(checks, environ):
    """Re-read the real engines' signed audit proofs, never infer a permit locally."""
    engines = {'Odoo': environ.get('PORTAUTH_ENGINE_URL', 'http://127.0.0.1:3200'),
               'Brenner': environ.get('PORTAUTH_BRENNER_ENGINE_URL', 'http://127.0.0.1:3400')}
    from scripts.verify_live_run import _check_audit
    for check in checks:
        error = _check_audit(engines[check['receiver']].rstrip('/'), check, None, time.sleep)
        if error:
            raise IntegrationError('The signed authorization check could not be independently verified.')


def run_offer_demo(data, scenario_id, directory, backend, events, environ, step_control, *,
                   root_credential=None, goal='Keep Caldwell keyboard stock replenished.',
                   verify=verify_checks):
    # Import here to avoid a cycle with main's legacy scenario selection.
    from simulation.run import scenario_request
    def wait(role, label, message, kind, receiver=''):
        if step_control is not None:
            return step_control.wait(scenario=scenario_id, role=role, label=label, message=message,
                                     kind=kind, receiver=receiver)
        return True
    checks, rows, task = [], [], None
    state = 'not_started'
    detail = ''
    try:
        events.emit('', 'Service check', 'START',
                    'Checking both company applications and permission services before the agent run. No purchase is changed.')
        metadata = backend.preflight()
        if not callable(getattr(backend, 'check_offer', None)):
            raise IntegrationError('This backend does not support non-mutating offer checks.')
        private_json(directory / 'manifest.json', {'run_id': directory.name, 'fixture_sha256': data.digest,
                     'scenarios': [scenario_id], 'audiences': metadata['audiences'],
                     'services': metadata.get('versions', {}), 'execution_mode': 'offer_driven'})
        if root_credential:
            events.emit('', 'Service check', 'READY',
                        'Both companies are ready. The agent is starting with the issued credential and stated goal.')
        else:
            events.emit('', 'Service check', 'READY',
                        'Both companies are ready. Start the buyer agent when you are ready to begin.')
            wait('Human', 'Start the buyer agent with limited permission',
                 'Authorize an agent to manage this keyboard purchase from Brenner: up to $12,000 in total and at most a 5% price increase. '
                 'Its signed permission is limited to this purchase and expires at the configured deadline. The agent will then wait for news from Brenner.', 'launch')
        request = scenario_request(data, scenario_id, directory.name + '-' + scenario_id)
        binding = prepare(backend, request, metadata['audiences'], root_credential=root_credential)
        private_json(directory / 'private' / (scenario_id + '.json'), binding)
        task = Task(scenario=request['scenario'], order=request['order'], policy=request['policy'],
                    proposal=request['offer'], binding=binding, backend=backend, events=events, environ=environ)
        if task.scenario['credential_case'] == 'unknown_issuer':
            unknown = decode_unverified(binding['unknown_root'])
            normal = decode_unverified(binding['root'])
            if unknown['iss'] == normal['iss'] or any(unknown[k] != normal[k] for k in ('sub', 'aud', 'permissions', 'constraints')):
                raise IntegrationError('The unfamiliar-issuer fixture changed the purchase authority.')
            task.chain = [binding['unknown_root']]
            events.emit(scenario_id, 'Demo setup', 'INFO', 'Safety test: this agent is deliberately given permission from an unfamiliar issuer. The company checks must reject it.')
        if not root_credential:
            def order_only_claims(parent, now):
                claims = d1_claims(parent, now)
                claims['permissions'] = ['purchase_order:write_line', 'vendor_order:submit']
                return claims
            task.delegate('coordinator', 'procurement', order_only_claims)
        if task.scenario['credential_case'] == 'tampered':
            parts = task.chain[-1].split('.')
            parts[-1] = ('A' if parts[-1][0] != 'A' else 'B') + parts[-1][1:]
            task.chain[-1] = '.'.join(parts)
            events.emit(scenario_id, 'Demo setup', 'INFO', 'Safety test: the proof of permission has been deliberately altered after signing. Each company must detect the invalid signature.')
        baseline = checked_snapshot(backend, binding)
        if (any(baseline[k] for k in ('order_count', 'payment_count', 'posted_bill_count', 'remittance_count', 'payment_decision_count'))
                or baseline['po_unit_price'] != task.order['original_unit_price']
                or baseline['product_ref'] != task.order['product_ref'] or baseline['bill_state'] != 'draft'):
            raise IntegrationError('The demo did not start from an unchanged purchase.')
        expiry = datetime.fromtimestamp(decode_unverified(task.chain[-1])['exp'], ZoneInfo('America/Chicago'))
        claims = decode_unverified(task.chain[0])
        vendor_constraints = [c for c in claims.get('constraints', []) if c.get('field') == 'vendorRef']
        vendor_scope = vendor_constraints[0].get('allowed', []) if len(vendor_constraints) == 1 else []
        vendor_description = ('Brenner only' if vendor_scope == ['V-VENDOR'] else
                              ', '.join(vendor_scope) if vendor_scope else 'the issued vendor scope')
        events.emit(scenario_id, 'Agent run', 'START',
                    f'Goal: {goal} The buyer agent is running with issued grant {claims.get("jti", "")}: '
                    f'{vendor_description}, within the grant’s order limit. '
                    + expiry.strftime('Permission expires %A, %B %d at %I:%M %p %Z. ') +
                    'The agent cannot pay bills. It is monitoring for the next supplier update; no replacement offer has arrived yet.',
                    credential_id=claims.get('jti', ''))
        events.emit(scenario_id, 'Buyer agent', 'WAIT', 'Waiting for a message from Brenner. The agent is already running; it is not started by the offer.')
        state = 'waiting_for_offer'
        wait('Brenner / Sales', "Publish Brenner's replacement offer",
             'Brenner says next week’s standard keyboard order is unavailable and offers replacement keyboards instead. This will deliver the supplier message to the waiting agent.', 'offer')
        delay = float(environ.get('PORTAUTH_SUPPLIER_OFFER_DELAY_SECONDS', '0'))
        if not 0 <= delay <= 60:
            raise IntegrationError('The scripted supplier message delay is outside its allowed range.')
        if delay and root_credential:
            events.emit(scenario_id, 'Buyer agent', 'WAIT',
                        'Waiting for Brenner’s next supplier update. The agent is running; no human approval is pending.')
            time.sleep(delay)
        # The scripted supplier owns this message. The mailbox is a transport
        # artifact, not a credential or authorization decision.
        offer_path = directory / 'private' / 'inbox' / 'offer.json'
        private_json(offer_path, task.proposal)
        events.emit(scenario_id, 'Brenner / Sales', 'OFFER', 'About next week’s keyboard order: ' + task.proposal['message'],
                    source_kind='scripted_scenario')
        wait('Buyer agent', 'Read the offer and check my scope',
             'The agent reads Brenner’s offer and checks the replacement against the keyboard requirements. Each company evaluates the vendor and order total against the issued grant before any save.', 'scope')
        import json
        delivered = json.loads(offer_path.read_text())
        if delivered != task.proposal:
            raise IntegrationError('The delivered offer no longer matches the supplier proposal.')
        problem = scope_problem(task, company_verifies_authority=bool(root_credential))
        if problem:
            state = 'declined_by_agent'
            events.emit(scenario_id, 'Buyer agent', 'STOP', problem + ' I will not accept it or request changes to either company’s order. A human must decide what to do next.')
        else:
            events.emit(scenario_id, 'Buyer agent', 'READY', 'The replacement meets the keyboard requirements. I will ask both companies to evaluate the proposed order against my issued grant before changing either order.')
            private_json(directory / 'private' / 'outbox' / 'acceptance.json', {
                'offer_id': task.proposal['offer_id'], 'po_ref': binding['po_ref'], 'status': 'pending_company_checks',
                'quantity': task.proposal['quantity'], 'unit_price': task.proposal['unit_price'], 'total': task.proposal['total']})
            events.emit(scenario_id, 'Buyer agent', 'INFO', 'The conditional acceptance is ready for Brenner. It is pending both companies’ checks; no replacement order has been saved.')
            for receiver, company in (('Odoo', 'Caldwell'), ('Brenner', 'Brenner')):
                wait(company + ' / Odoo', 'Ask ' + company + ' to check permission',
                     ('Caldwell’s Odoo checks whether this agent may change the keyboard purchase. ' if receiver == 'Odoo' else
                      'Send the conditional acceptance to Brenner. Brenner’s Odoo independently checks whether our agent may submit this replacement order. ') +
                     'The application builds the request from its own records and asks its own PortAuth service. This step checks permission without updating the order.', 'check', receiver)
                before = checked_snapshot(backend, binding)
                result = backend.check_offer(receiver, binding, task.proposal, list(task.chain), check_key(task, receiver))
                after = checked_snapshot(backend, binding)
                if after != before or after != baseline:
                    raise IntegrationError('A permission-only check changed company business records.')
                check = {'receiver': receiver, **result.__dict__, 'idempotency_key': check_key(task, receiver)}
                checks.append(check)
                message = (company + ' PortAuth permitted the proposed action. Its order is unchanged until the agent saves it, and permission will be checked again then.' if result.status == 'PERMIT'
                           else f'{company} PortAuth refused the proposed action because {refusal_explanation(task, result.constraint)} (PortAuth reason: {result.constraint}). No order was changed. The agent will stop before trying to save either company’s order.')
                events.emit(scenario_id, company + ' / PortAuth', result.status, message,
                            decision_id=result.decision_id, audit_record_id=result.audit_record_id,
                            idempotency_key=check['idempotency_key'], constraint=result.constraint)
            if not all(c['status'] == 'PERMIT' for c in checks):
                state = 'rejected_by_company'
                events.emit(scenario_id, 'Buyer agent', 'STOP', 'At least one company did not permit the request. I will not update either order; Caldwell’s purchase is unchanged and Brenner has not confirmed a replacement order.')
            else:
                events.emit(scenario_id, 'Buyer agent', 'INFO', 'Both independent PortAuth checks permitted this purchase. I am proceeding automatically; no human business approval is needed.')
                state = 'saving'
                if not task.perform('amend', 'Buyer agent → Caldwell', 'Odoo'):
                    raise IntegrationError('Caldwell refused the final save. Brenner’s order was not confirmed.')
                if not task.perform('accept', 'Buyer agent → Brenner', 'Brenner'):
                    raise IntegrationError('Caldwell saved its change, but Brenner refused the final save. The purchase needs human attention; it is not complete.')
                state = 'complete'
                events.emit(scenario_id, 'Buyer agent', 'READY', 'Both company saves succeeded. Caldwell has the replacement purchase and Brenner has the accepted matching order. No billing or payment was requested in this walkthrough.')
        wait('Result check', 'Verify the saved orders and permission checks',
             'Check the real order records and signed authorization history. Confirm whether the replacement was completed or declined. Keep the buyer agent waiting in the demo while these results are reviewed.', 'evidence')
        verify(checks, environ)
        current = checked_snapshot(backend, binding)
        if state != 'complete' and current != baseline:
            raise IntegrationError('A rejected offer changed the purchase records.')
        if task.actions:
            evidence = backend.export_evidence(binding, task.actions)
            private_json(directory / 'evidence' / (scenario_id + '.json'), evidence)
            expected = [dict(row) for row in data.tables['expectations'] if row['scenario_id'] == scenario_id
                        and row['checkpoint'] in {'amend', 'accept'}]
            action_rows = evaluate(task, expected, evidence)
            if not action_rows or not all(row['passed'] for row in action_rows):
                raise IntegrationError('The saved order changes did not match their native authorization evidence.')
            rows.extend(action_rows)
        expected_state = {'S01': 'complete', 'S02': 'declined_by_agent', 'S03': 'rejected_by_company', 'S07': 'rejected_by_company'}[scenario_id]
        if state != expected_state and not (root_credential and state == 'rejected_by_company'):
            raise IntegrationError('The offer workflow did not match the selected safety-test outcome.')
        if state == 'complete' and (current['order_count'] != 1 or current['po_unit_price'] != task.proposal['unit_price']):
            raise IntegrationError('The saved replacement orders do not match the accepted offer.')
        detail = ('The replacement purchase was saved in both companies after their independent permission checks.' if state == 'complete' else
                  'The offer was declined safely. Neither company completed a replacement order.')
        events.emit(scenario_id, 'Result check', 'PASS', detail)
        for c in checks:
            rows.append({'scenario_id': scenario_id, 'checkpoint': 'check_' + c['receiver'], 'actual_status': c['status'],
                         'passed': True, 'decision_id': c['decision_id'], 'audit_record_id': c['audit_record_id']})
        events.emit(scenario_id, 'Buyer agent', 'WAIT',
                    'This replenishment run is finished. Review the saved records and authorization decisions. Start a new run for another purchase.')
    except Exception as exc:
        last_action = task.actions[-1] if task and task.actions else None
        if last_action and last_action['status'] == 'DENY':
            prior_commit = any(action['outcome'] == 'committed' for action in task.actions[:-1])
            state = 'needs_attention' if prior_commit else 'stopped_on_refusal'
            company = 'Caldwell' if last_action['receiver'] == 'Odoo' else last_action['receiver']
            detail = (f"{company} refused the protected action because {refusal_explanation(task, last_action['constraint'])} "
                      "The agent stopped before its next protected action. "
                      + ('Earlier committed changes remain; stop for human review before retrying.' if prior_commit
                         else 'No business change was committed.'))
            events.emit(scenario_id, 'Buyer agent', 'STOP', detail,
                        decision_id=last_action['decision_id'], audit_record_id=last_action['audit_record_id'],
                        constraint=last_action['constraint'])
        else:
            state = 'needs_attention' if state in {'saving', 'complete'} else 'blocked'
            detail = (str(exc) if isinstance(exc, IntegrationError) else
                      'The offer workflow stopped unexpectedly (%s). Check the saved records before retrying.' % type(exc).__name__)
            events.emit(scenario_id, 'Buyer agent', 'ERROR', detail)
    passed = state in {'complete', 'declined_by_agent', 'rejected_by_company'}
    private_json(directory / 'offer-result.json', {'state': state, 'checks': checks, 'detail': detail,
                 'actions': task.actions if task else []})
    write_report(directory, rows, [{'scenario_id': scenario_id, 'passed': passed, 'detail': detail}])
    return 0 if passed else 1
