"""Run with ``odoo shell`` to verify hosted UAT role separation."""

from __future__ import annotations

import json
import os


credential_file = os.environ.get("UAT_CREDENTIAL_FILE", "/run/secrets/uat-logins.json")
module = os.environ["UAT_ROLE_MODULE"]
with open(credential_file, encoding="utf-8") as stream:
    credentials = json.load(stream)

group_names = {
    "credential_admin": f"{module}.group_portauth_credential_admin",
    "approver": f"{module}.group_portauth_approver",
    "auditor": f"{module}.group_portauth_auditor",
}
if module == "portauth_odoo":
    group_names["controller"] = "portauth_odoo.group_portauth_controller"
expected = {
    "credential_admin": {"credential_admin": True, "approver": False, "auditor": True},
    "approver": {"credential_admin": False, "approver": True, "auditor": True},
    "auditor": {"credential_admin": False, "approver": False, "auditor": True},
    "ordinary": {"credential_admin": False, "approver": False, "auditor": False},
}
if module == "portauth_odoo":
    expected["controller"] = {"credential_admin": False, "approver": False,
                               "auditor": True, "controller": True}
    for role in ("credential_admin", "approver", "auditor", "ordinary"):
        expected[role]["controller"] = False

for role, account in credentials["users"].items():
    if role == "controller" and module != "portauth_odoo":
        continue
    user = env["res.users"].search([("login", "=", account["login"])], limit=1)  # noqa: F821
    if not user:
        raise AssertionError(f"missing UAT user: {role}")
    actual = {name: user.has_group(xml_id) for name, xml_id in group_names.items()}
    if actual != expected[role]:
        raise AssertionError(f"wrong groups for {role}: {actual}")
    if user._is_admin():
        raise AssertionError(f"UAT role unexpectedly has system administration: {role}")

print(f"PASS: four role-separated UAT users verified for {module}.")
