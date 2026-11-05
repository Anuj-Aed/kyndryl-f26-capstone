"""Run the hosted Caldwell credential-administration UAT through Odoo's web API."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from http.cookiejar import CookieJar
from typing import Any
from urllib import request


class UatFailure(RuntimeError):
    pass


class OdooRpcError(UatFailure):
    def __init__(self, error: dict[str, Any]):
        data = error.get("data") if isinstance(error.get("data"), dict) else {}
        self.name = str(data.get("name") or error.get("code") or "Odoo RPC error")
        self.message = str(data.get("message") or error.get("message") or "Odoo RPC error")
        super().__init__(f"{self.name}: {self.message}")


@dataclass
class Session:
    base_url: str
    database: str
    opener: Any

    @classmethod
    def login(cls, base_url: str, database: str, login: str, password: str) -> "Session":
        session = cls(
            base_url.rstrip("/"),
            database,
            request.build_opener(request.HTTPCookieProcessor(CookieJar())),
        )
        result = session.rpc("/web/session/authenticate", {
            "db": database,
            "login": login,
            "password": password,
        })
        if not isinstance(result, dict) or not result.get("uid"):
            raise UatFailure(f"Login failed for {login}.")
        return session

    def rpc(self, path: str, params: dict[str, Any]) -> Any:
        payload = json.dumps({"jsonrpc": "2.0", "method": "call", "params": params, "id": 1}).encode()
        http_request = request.Request(
            self.base_url + path,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with self.opener.open(http_request, timeout=30) as response:
                body = json.loads(response.read())
        except Exception as exc:
            raise UatFailure(f"Hosted UAT request failed at {path}: {type(exc).__name__}") from exc
        if not isinstance(body, dict):
            raise UatFailure(f"Hosted UAT returned invalid JSON at {path}.")
        if body.get("error"):
            raise OdooRpcError(body["error"])
        return body.get("result")

    def call(self, model: str, method: str, args: list[Any], **kwargs: Any) -> Any:
        return self.rpc(f"/web/dataset/call_kw/{model}/{method}", {
            "model": model,
            "method": method,
            "args": args,
            "kwargs": kwargs,
        })


def expect_denied(label: str, action: Any) -> None:
    try:
        action()
    except OdooRpcError as exc:
        if "AccessError" not in exc.name and "access" not in exc.message.lower() and "role" not in exc.message.lower():
            raise UatFailure(f"{label} failed for the wrong reason: {exc}") from exc
        print(f"PASS  {label}")
        return
    raise UatFailure(f"{label} unexpectedly succeeded.")


def record_id(value: Any) -> int:
    if isinstance(value, int):
        return value
    if isinstance(value, list) and len(value) == 1 and isinstance(value[0], int):
        return value[0]
    raise UatFailure("Odoo did not return the created credential record ID.")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="https://caldwell.16-59-247-54.sslip.io")
    parser.add_argument("--database", default="portauth_test")
    args = parser.parse_args()

    accounts = {
        "credential_admin": ("uat.credential.admin", "uat.credential.admin"),
        "approver": ("uat.approver", "uat.approver"),
        "auditor": ("uat.auditor", "uat.auditor"),
        "controller": ("uat.controller", "uat.controller"),
        "ordinary": ("uat.ordinary", "uat.ordinary"),
    }
    sessions: dict[str, Session] = {}
    for role, (login, password) in accounts.items():
        sessions[role] = Session.login(args.base_url, args.database, login, password)
        print(f"PASS  {role} can log in")

    expiry = datetime.now(timezone.utc) + timedelta(hours=2)
    suffix = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    values = {
        "name": f"Automated hosted UAT {suffix}",
        "purpose": "procurement_coordination",
        "agent_id": f"agent:hosted-uat-{suffix.lower()}",
        "audience": "http://portauth-engine:3200",
        "permissions_text": "purchase_order:write_line\nvendor_order:submit",
        "restriction_mode": "none",
        "constraints_json": "[]",
        "valid_until": expiry.strftime("%Y-%m-%d %H:%M:%S"),
    }
    expect_denied(
        "business approver cannot create credentials",
        lambda: sessions["approver"].call("portauth.credential", "create", [values]),
    )
    expect_denied(
        "ordinary user cannot create credentials",
        lambda: sessions["ordinary"].call("portauth.credential", "create", [values]),
    )

    credential_id: int | None = None
    issued = False
    try:
        credential_id = record_id(
            sessions["credential_admin"].call("portauth.credential", "create", [values])
        )
        print("PASS  credential administrator created a Draft grant")

        sessions["credential_admin"].call("portauth.credential", "action_issue", [[credential_id]])
        rows = sessions["credential_admin"].call(
            "portauth.credential",
            "read",
            [[credential_id]],
            fields=["state", "credential_id", "credential_token", "issuer_id"],
        )
        row = rows[0] if isinstance(rows, list) and rows else {}
        if not (
            row.get("state") == "active"
            and row.get("credential_id")
            and row.get("credential_token")
            and row.get("issuer_id")
        ):
            raise UatFailure("Issued credential was not saved as Active with issuer confirmation.")
        issued = True
        external_id = row["credential_id"]
        print("PASS  live issuer created the credential and Odoo saved it as Active")

        issue_events = sessions["auditor"].call(
            "portauth.admin.event",
            "search_read",
            [[["credential_id", "=", external_id], ["action", "=", "issue"]]],
            fields=["action", "actor_id", "credential_id"],
            limit=2,
        )
        if len(issue_events) != 1 or not issue_events[0].get("actor_id"):
            raise UatFailure("Auditor could not find exactly one issuance audit event.")
        print("PASS  auditor can see the issuance audit event and actor")

        expect_denied(
            "ordinary user cannot read administrative audit events",
            lambda: sessions["ordinary"].call(
                "portauth.admin.event", "search_read", [[]], fields=["action"], limit=1
            ),
        )

        sessions["credential_admin"].call(
            "portauth.credential", "write", [[credential_id], {"revoke_reason": "Hosted UAT cleanup"}]
        )
        sessions["credential_admin"].call("portauth.credential", "action_revoke", [[credential_id]])
        revoked_rows = sessions["credential_admin"].call(
            "portauth.credential", "read", [[credential_id]], fields=["state", "credential_id"]
        )
        if revoked_rows[0].get("state") != "revoked":
            raise UatFailure("UAT cleanup revocation was not saved.")
        print("PASS  credential administrator revoked the test credential")

        revoke_events = sessions["auditor"].call(
            "portauth.admin.event",
            "search_read",
            [[["credential_id", "=", external_id], ["action", "=", "revoke"]]],
            fields=["action", "actor_id", "credential_id"],
            limit=2,
        )
        if len(revoke_events) != 1:
            raise UatFailure("Auditor could not find exactly one revocation audit event.")
        print("PASS  auditor can see the revocation audit event")
    finally:
        if credential_id is not None and not issued:
            try:
                sessions["credential_admin"].call("portauth.credential", "unlink", [[credential_id]])
            except UatFailure:
                pass

    print("RESULT Hosted credential UAT passed (controller role login verified; temporary credential revoked).")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except UatFailure as exc:
        print(f"RESULT Hosted credential UAT failed: {exc}", file=sys.stderr)
        raise SystemExit(1) from None
