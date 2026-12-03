"""Private client for role-owned delegation services."""

from __future__ import annotations

import json
import os
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


class AgentServiceError(RuntimeError):
    pass


def _configuration(role, environ):
    prefix = "PORTAUTH_AGENT_" + role.upper()
    url, token = environ.get(prefix + "_URL", ""), environ.get(prefix + "_TOKEN", "")
    if bool(url) != bool(token):
        raise AgentServiceError(f"{role} delegation service URL and token must be configured together")
    return url.rstrip("/"), token


def is_configured(role, environ=None):
    url, token = _configuration(role, os.environ if environ is None else environ)
    return bool(url and token)


def _request(role, path, *, body=None, environ=None, timeout=15):
    env = os.environ if environ is None else environ
    url, token = _configuration(role, env)
    if not url:
        raise AgentServiceError(f"{role} delegation service is not configured")
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"} or not parts.netloc or parts.username or parts.password or parts.query or parts.fragment:
        raise AgentServiceError(f"{role} delegation service URL is invalid")
    encoded = None if body is None else json.dumps(body, allow_nan=False).encode("utf-8")
    headers = {"Authorization": "Bearer " + token}
    if encoded is not None:
        headers["Content-Type"] = "application/json"
    request = Request(url + path, data=encoded, headers=headers, method="GET" if encoded is None else "POST")
    try:
        with urlopen(request, timeout=timeout) as response:
            raw = response.read(4 * 1024 * 1024 + 1)
            status = response.status
    except HTTPError as exc:
        exc.close()
        raise AgentServiceError(f"{role} delegation service request failed") from None
    except (URLError, OSError, TimeoutError):
        raise AgentServiceError(f"{role} delegation service request failed") from None
    if status != 200 or len(raw) > 4 * 1024 * 1024:
        raise AgentServiceError(f"{role} delegation service returned an invalid response")
    try:
        return json.loads(raw)
    except (ValueError, UnicodeError):
        raise AgentServiceError(f"{role} delegation service returned invalid JSON") from None


def check_health(role, environ=None):
    body = _request(role, "/health", environ=environ)
    if body != {"ready": True, "role": role}:
        raise AgentServiceError(f"{role} delegation service identity did not match")


def delegate(role, chain, *, bill_id=None, product_id=None, expired_fixture=False, environ=None):
    request = {"chain": list(chain)}
    if bill_id is not None:
        request["bill_id"] = str(bill_id)
    if product_id is not None:
        request["product_id"] = str(product_id)
    if expired_fixture:
        request["expired_fixture"] = True
    body = _request(role, "/delegate", body=request, environ=environ)
    result = body.get("chain") if isinstance(body, dict) else None
    if (not isinstance(result, list) or len(result) != len(chain) + 1
            or result[:-1] != list(chain) or any(not isinstance(token, str) for token in result)):
        raise AgentServiceError(f"{role} delegation service returned an invalid chain")
    return result


def expire_payment_fixture(chain, *, environ=None):
    body = _request("ap", "/fixture/expire", body={"chain": list(chain)}, environ=environ)
    result = body.get("chain") if isinstance(body, dict) else None
    if (not isinstance(result, list) or len(result) != len(chain)
            or result[:-1] != list(chain)[:-1] or any(not isinstance(token, str) for token in result)):
        raise AgentServiceError("AP agent service returned an invalid expired fixture")
    return result


def execute(role, payload, *, preview=False, environ=None):
    body = _request(role, "/check" if preview else "/perform", body=payload, environ=environ)
    if (not isinstance(body, dict) or set(body) != {"status", "body"}
            or type(body["status"]) is not int
            or not isinstance(body["body"], (dict, list, bool, str, int, float, type(None)))):
        raise AgentServiceError(f"{role} agent service returned an invalid action response")
    return body["status"], body["body"]


def isolated_mode(environ=None):
    env = os.environ if environ is None else environ
    configured = [is_configured(role, env) for role in ("coordinator", "procurement", "ap", "payments")]
    if any(configured) and not all(configured):
        raise AgentServiceError("all four agent services must be configured together")
    if env.get("PORTAUTH_AGENT_SERVICES_REQUIRED") == "1" and not all(configured):
        raise AgentServiceError("all four required agent services must be configured")
    return all(configured)
