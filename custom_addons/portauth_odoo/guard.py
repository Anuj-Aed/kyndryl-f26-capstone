"""Odoo's fail-closed adapter to the shared PortAuth authorization client."""

import os

from odoo.exceptions import AccessError

from portauth_chain.authorization import AuthorizationResult, authorize
from portauth_chain.denials import denial_message

from . import evidence, ingress

VERIFIER_TIMEOUT = 2.0


def reject(operation, reason, *, result=None, headers=None):
    result = result if result is not None else AuthorizationResult(False, error=reason)
    secrets = (*headers.chain, headers.raw_chain, headers.idempotency_key) if headers else ()
    raise AccessError(denial_message(operation, result, secrets=secrets))


def request_headers(operation):
    headers = ingress.current()
    if headers is None:
        reject(operation, "ingress_missing")
    return headers


def require_authorized(env, operation, resource, context):
    headers = request_headers(operation)
    # Only this administrator-managed configuration read is elevated, never business records.
    presenter = env.user.sudo().portauth_agent_id
    if not presenter:
        reject(operation, "agent_identity_missing", headers=headers)
    result = evidence.authorize_once(
        env,
        headers=headers,
        presenter_id=presenter,
        operation=operation,
        resource=resource,
        context=context,
        authorize_call=lambda: authorize(
            credentials=headers.chain, presenter_id=presenter, operation=operation,
            resource=resource, context=context, idempotency_key=headers.idempotency_key,
            engine_url=os.environ.get("PORTAUTH_ENGINE_URL", "http://portauth-engine:3200"),
            timeout=VERIFIER_TIMEOUT,
        ),
    )
    if not result.allowed:
        reject(operation, result.error, result=result, headers=headers)
    return result


def remember_result(env, authorization, value):
    evidence.remember_business_result(env.registry, authorization, value)
