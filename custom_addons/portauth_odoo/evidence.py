"""Durable decision/idempotency lifecycle for protected Odoo mutations.

Evidence writes use short, independent cursors. They never commit the business
cursor, so a decision and its attempt remain observable after the protected
transaction rolls back.
"""

from __future__ import annotations

import base64
import hashlib
import json
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

from odoo import SUPERUSER_ID

try:
    from psycopg2 import errors as pg_errors
except ImportError:  # pragma: no cover - Odoo always installs psycopg2
    pg_errors = None


OWN_CURSOR_RETRIES = 3


def _json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _claims(chain: tuple[str, ...]) -> tuple[list[str], list[Any]]:
    """Extract evidence fields without treating unverified claims as authority."""
    issuers, permissions = [], []
    for token in chain:
        try:
            part = token.split(".")[1]
            payload = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
        except (IndexError, ValueError, TypeError, UnicodeError, json.JSONDecodeError):
            continue
        if isinstance(payload, dict):
            issuer = payload.get("iss")
            if isinstance(issuer, str):
                issuers.append(issuer)
            permission = payload.get("permissions")
            if permission is not None:
                permissions.append(permission)
    return issuers, permissions


def _fingerprint(presenter_id: str, operation: str, resource: str, context: dict, chain: tuple[str, ...]) -> str:
    document = {
        "presenter_id": presenter_id,
        "operation": operation,
        "resource": resource,
        "context": context,
        "chain": list(chain),
    }
    return hashlib.sha256(_json(document).encode()).hexdigest()


def _retryable(exc: Exception) -> bool:
    if pg_errors is None:
        return False
    return isinstance(exc, (pg_errors.SerializationFailure, pg_errors.DeadlockDetected))


def _own_cursor(registry, callback: Callable[[Any], Any]):
    for attempt in range(OWN_CURSOR_RETRIES):
        try:
            with registry.cursor() as cr:
                value = callback(cr)
                cr.commit()
                return value
        except Exception as exc:
            if not _retryable(exc) or attempt + 1 == OWN_CURSOR_RETRIES:
                raise
            time.sleep(0.01 * (attempt + 1))
    raise AssertionError("unreachable")


def _row(cr, decision_id: int | None = None, key: str | None = None):
    if decision_id is not None:
        cr.execute(
            """SELECT id, name, idempotency_key, presenter_id, request_fingerprint,
                      verdict, failing_constraint, engine_audit_id,
                      engine_response_json, final_outcome, business_result_json
                 FROM portauth_decision WHERE id = %s""",
            [decision_id],
        )
    else:
        cr.execute(
            """SELECT id, name, idempotency_key, presenter_id, request_fingerprint,
                      verdict, failing_constraint, engine_audit_id,
                      engine_response_json, final_outcome, business_result_json
                 FROM portauth_decision WHERE idempotency_key = %s""",
            [key],
        )
    values = cr.fetchone()
    if not values:
        return None
    columns = (
        "id", "name", "idempotency_key", "presenter_id", "request_fingerprint",
        "verdict", "failing_constraint", "engine_audit_id", "engine_response_json",
        "final_outcome", "business_result_json",
    )
    return dict(zip(columns, values))


def _claim(registry, *, key: str, presenter_id: str, operation: str, resource: str,
           context: dict, chain: tuple[str, ...], fingerprint: str):
    issuers, permissions = _claims(chain)
    local_id = str(uuid.uuid4())

    def transaction(cr):
        cr.execute(
            """INSERT INTO portauth_decision
                   (name, idempotency_key, presenter_id, operation, resource,
                    request_fingerprint, chain_json, issuers_json, permissions_json,
                    context_json, verdict, final_outcome,
                    create_uid, create_date, write_uid, write_date)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                       'pending', 'pending', %s, NOW(), %s, NOW())
               ON CONFLICT (idempotency_key) DO NOTHING
               RETURNING id""",
            [
                local_id, key, presenter_id, operation, resource, fingerprint,
                _json(list(chain)), _json(issuers), _json(permissions), _json(context),
                SUPERUSER_ID, SUPERUSER_ID,
            ],
        )
        inserted = cr.fetchone()
        decision = _row(cr, decision_id=inserted[0]) if inserted else _row(cr, key=key)
        return decision, bool(inserted)

    return _own_cursor(registry, transaction)


def _new_attempt(registry, decision_id: int, outcome: str = "pending", detail: str | None = None,
                 claim_retry: bool = False):
    request_id = str(uuid.uuid4())

    def transaction(cr):
        cr.execute("SELECT id, final_outcome FROM portauth_decision WHERE id = %s FOR UPDATE", [decision_id])
        locked = cr.fetchone()
        if not locked:
            raise RuntimeError("PortAuth decision disappeared while creating an attempt")
        if claim_retry and locked[1] not in {"rolled_back", "error"}:
            return None
        if claim_retry:
            cr.execute(
                """UPDATE portauth_decision
                      SET final_outcome = 'pending', write_uid = %s, write_date = NOW()
                    WHERE id = %s""",
                [SUPERUSER_ID, decision_id],
            )
        cr.execute(
            "SELECT COALESCE(MAX(attempt_number), 0) + 1 FROM portauth_attempt WHERE decision_id = %s",
            [decision_id],
        )
        number = cr.fetchone()[0]
        cr.execute(
            """INSERT INTO portauth_attempt
                   (decision_id, request_id, attempt_number, outcome, started_at, finished_at, detail,
                    create_uid, create_date, write_uid, write_date)
               VALUES (%s, %s, %s, %s, NOW(), CASE WHEN %s = 'pending' THEN NULL ELSE NOW() END, %s,
                       %s, NOW(), %s, NOW()) RETURNING id""",
            [decision_id, request_id, number, outcome, outcome, detail, SUPERUSER_ID, SUPERUSER_ID],
        )
        return cr.fetchone()[0]

    return _own_cursor(registry, transaction)


def _constraint(result) -> str:
    response = result.response if isinstance(result.response, dict) else {}
    rows = response.get("constraintResults")
    if isinstance(rows, list):
        for row in rows:
            if isinstance(row, dict) and row.get("pass") is False and isinstance(row.get("field"), str):
                return row["field"][:200]
    return (result.error or "")[:200]


def _record_engine_result(registry, decision_id: int, result):
    verdict = "permit" if result.allowed else ("deny" if result.decision_id else "error")
    outcome = "pending" if result.allowed else ("denied" if verdict == "deny" else "error")
    constraint = "" if result.allowed else _constraint(result)
    response = result.response if isinstance(result.response, dict) else {}

    def transaction(cr):
        cr.execute(
            """UPDATE portauth_decision
                  SET verdict = %s, failing_constraint = %s, engine_audit_id = %s,
                      engine_response_json = %s, final_outcome = %s,
                      write_uid = %s, write_date = NOW()
                WHERE id = %s""",
            [verdict, constraint or None, result.decision_id, _json(response), outcome, SUPERUSER_ID, decision_id],
        )

    _own_cursor(registry, transaction)
    return verdict, outcome, constraint


def _finish(registry, decision_id: int, attempt_id: int, outcome: str, detail: str | None = None):
    def transaction(cr):
        cr.execute(
            """UPDATE portauth_attempt
                  SET outcome = %s, finished_at = NOW(), detail = COALESCE(%s, detail),
                      write_uid = %s, write_date = NOW()
                WHERE id = %s AND outcome = 'pending'""",
            [outcome, detail, SUPERUSER_ID, attempt_id],
        )
        if cr.rowcount:
            cr.execute(
                """UPDATE portauth_decision
                      SET final_outcome = %s, write_uid = %s, write_date = NOW()
                    WHERE id = %s""",
                [outcome, SUPERUSER_ID, decision_id],
            )

    _own_cursor(registry, transaction)


@dataclass(frozen=True)
class GuardResult:
    allowed: bool
    decision_id: str | None = None
    error: str | None = None
    message: str = ""
    http_status: int | None = None
    response: dict[str, Any] = field(default_factory=dict)
    local_decision_id: str = ""
    replayed: bool = False
    business_result: Any = None
    _record_id: int = field(default=0, repr=False)
    _attempt_id: int = field(default=0, repr=False)


def _guard_result(decision: dict, *, allowed: bool, error: str | None = None,
                  message: str = "", replayed: bool = False, attempt_id: int = 0):
    try:
        response = json.loads(decision["engine_response_json"] or "{}")
    except (ValueError, TypeError):
        response = {}
    try:
        business_result = json.loads(decision["business_result_json"]) if decision["business_result_json"] else None
    except (ValueError, TypeError):
        business_result = None
    return GuardResult(
        allowed=allowed,
        decision_id=decision["engine_audit_id"],
        error=error,
        message=message,
        response=response,
        local_decision_id=decision["name"],
        replayed=replayed,
        business_result=business_result,
        _record_id=decision["id"],
        _attempt_id=attempt_id,
    )


def authorize_once(env, *, headers, presenter_id: str, operation: str, resource: str,
                   context: dict, authorize_call: Callable[[], Any]) -> GuardResult:
    """Authorize or reuse one logical action and attach its transaction callbacks."""
    fingerprint = _fingerprint(presenter_id, operation, resource, context, headers.chain)
    decision, inserted = _claim(
        env.registry,
        key=headers.idempotency_key,
        presenter_id=presenter_id,
        operation=operation,
        resource=resource,
        context=context,
        chain=headers.chain,
        fingerprint=fingerprint,
    )
    if decision["request_fingerprint"] != fingerprint or decision["presenter_id"] != presenter_id:
        attempt_id = _new_attempt(env.registry, decision["id"], "error", "idempotency_key_reused")
        return _guard_result(
            decision, allowed=False, error="idempotency_key_reused",
            message="Idempotency key was already used for a different action", attempt_id=attempt_id,
        )

    if not inserted:
        if decision["verdict"] == "permit" and decision["final_outcome"] == "committed":
            attempt_id = _new_attempt(env.registry, decision["id"], "replayed")
            return _guard_result(decision, allowed=True, replayed=True, attempt_id=attempt_id)
        if decision["verdict"] == "deny":
            attempt_id = _new_attempt(env.registry, decision["id"], "denied")
            response = json.loads(decision["engine_response_json"] or "{}")
            return _guard_result(
                decision, allowed=False, error=response.get("error") or "denied",
                message="PortAuth reused the original denial", replayed=True, attempt_id=attempt_id,
            )
        if decision["verdict"] in {"pending", "permit"} and decision["final_outcome"] == "pending":
            attempt_id = _new_attempt(env.registry, decision["id"], "error", "idempotency_in_progress")
            return _guard_result(
                decision, allowed=False, error="idempotency_in_progress",
                message="The original request is still in progress", attempt_id=attempt_id,
            )

    retrying = not inserted and decision["final_outcome"] in {"rolled_back", "error"}
    attempt_id = _new_attempt(env.registry, decision["id"], claim_retry=retrying)
    if attempt_id is None:
        attempt_id = _new_attempt(env.registry, decision["id"], "error", "idempotency_in_progress")
        current = _own_cursor(env.registry, lambda cr: _row(cr, decision_id=decision["id"]))
        return _guard_result(
            current, allowed=False, error="idempotency_in_progress",
            message="The original request is still in progress", attempt_id=attempt_id,
        )
    if not inserted and decision["verdict"] == "permit" and decision["final_outcome"] == "rolled_back":
        result = _guard_result(decision, allowed=True, attempt_id=attempt_id)
    else:
        engine_result = authorize_call()
        verdict, outcome, _ = _record_engine_result(env.registry, decision["id"], engine_result)
        decision = _own_cursor(env.registry, lambda cr: _row(cr, decision_id=decision["id"]))
        if verdict != "permit":
            _finish(env.registry, decision["id"], attempt_id, outcome)
            return _guard_result(
                decision,
                allowed=False,
                error=engine_result.error,
                message=engine_result.message,
                attempt_id=attempt_id,
            )
        result = _guard_result(decision, allowed=True, attempt_id=attempt_id)

    env.cr.postcommit.add(lambda: _finish(env.registry, result._record_id, result._attempt_id, "committed"))
    env.cr.postrollback.add(lambda: _finish(env.registry, result._record_id, result._attempt_id, "rolled_back"))
    return result


def remember_business_result(registry, result: GuardResult, value: Any) -> None:
    """Attach the adapter result used by a later committed replay."""
    if result.replayed:
        return
    try:
        encoded = _json(value)
    except (ValueError, TypeError, RecursionError, UnicodeError):
        encoded = "null"

    def transaction(cr):
        cr.execute(
            """UPDATE portauth_decision
                  SET business_result_json = %s, write_uid = %s, write_date = NOW()
                WHERE id = %s AND verdict = 'permit'""",
            [encoded, SUPERUSER_ID, result._record_id],
        )

    _own_cursor(registry, transaction)
