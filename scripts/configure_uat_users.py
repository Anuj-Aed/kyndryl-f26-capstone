"""Run with ``odoo shell`` to create the four hosted UAT role accounts."""

from __future__ import annotations

import json
import os

from odoo import Command


credential_file = os.environ.get("UAT_CREDENTIAL_FILE", "/run/secrets/uat-logins.json")
module = os.environ["UAT_ROLE_MODULE"]
if module not in {"portauth_odoo", "portauth_brenner"}:
    raise RuntimeError(f"unsupported UAT role module: {module}")

with open(credential_file, encoding="utf-8") as stream:
    credentials = json.load(stream)

admin = env.ref("base.user_admin")  # noqa: F821 - provided by odoo shell
admin.write({"password": credentials["admin"]["password"]})

roles = {
    "credential_admin": f"{module}.group_portauth_credential_admin",
    "approver": f"{module}.group_portauth_approver",
    "auditor": f"{module}.group_portauth_auditor",
    "ordinary": "base.group_user",
}
if module == "portauth_odoo":
    roles["controller"] = "portauth_odoo.group_portauth_controller"
names = {
    "credential_admin": "UAT Credential Administrator",
    "approver": "UAT Business Approver",
    "auditor": "UAT Auditor",
    "ordinary": "UAT Ordinary User",
    "controller": "UAT Controller",
}
for role, group_xml_id in roles.items():
    account = credentials["users"][role]
    values = {
        "name": names[role],
        "login": account["login"],
        "password": account["password"],
        "active": True,
        "share": False,
        "tz": "America/Chicago",
        "group_ids": [Command.set([env.ref(group_xml_id).id] + (
            [env.ref("account.group_account_invoice").id, env.ref("purchase.group_purchase_user").id]
            if role == "controller" else []))],  # noqa: F821
    }
    user = env["res.users"].search([("login", "=", account["login"])], limit=1)  # noqa: F821
    if user:
        user.write(values)
    else:
        env["res.users"].create(values)  # noqa: F821

env.cr.commit()  # noqa: F821
print(f"Configured {len(roles)} role-separated UAT users for {module}.")
