"""Read Odoo's durable native evidence through its namespace-scoped auditor API."""
import os

from simulation.clients import http_json
from simulation.clients import IntegrationError


def _call(method, body):
    key = os.environ.get("PORTAUTH_FINANCE_ADMIN_KEY", "")
    if not key:
        raise IntegrationError("Configure PORTAUTH_FINANCE_ADMIN_KEY for native evidence reads")
    url = os.environ.get("PORTAUTH_ODOO_URL", "http://127.0.0.1:8069").rstrip("/")
    database = os.environ.get("PORTAUTH_ODOO_DATABASE", "portauth_test")
    try:
        status, payload = http_json(f"{url}/json/2/portauth.decision/{method}", body,
                                    {"Authorization": "Bearer " + key, "X-Odoo-Database": database}, timeout=10)
    except Exception:
        raise IntegrationError(f"Evidence {method} request failed") from None
    if status != 200:
        raise IntegrationError(f"Evidence {method} failed (HTTP {status})")
    return payload


def preflight():
    metadata = _call("evidence_preflight", {})
    if (not isinstance(metadata, dict) or not {"native_evidence", "idempotent_payment"}
            <= set(metadata.get("capabilities", []))):
        raise IntegrationError("The installed Odoo evidence/receipt lifecycle is incomplete")
    return metadata


def _read(binding, queries=None):
    if not isinstance(binding, dict) or not binding.get("namespace"):
        raise IntegrationError("Evidence reads require a scenario namespace")
    return _call("scenario_evidence", {"namespace": binding["namespace"], "queries": queries})


def resolve_action(action, binding, key, http_status, body):
    if action not in {"amend", "post", "pay"} or http_status not in {200, 201, 403}:
        raise IntegrationError("Invalid evidence action or HTTP outcome")
    records = _read(binding, [{"receiver": "Odoo", "idempotency_key": key, "action": action}])
    if not isinstance(records, dict) or not isinstance(records.get("decisions"), list):
        raise IntegrationError("Invalid native evidence response")
    return records["decisions"][0] if records["decisions"] else {"outcome": "pending"}


def snapshot(binding):
    return _read(binding)


def export_evidence(binding, actions):
    return _read(binding, actions)
