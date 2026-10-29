"""The email-to-product step is isolated and requires no LLM."""

import inspect
from datetime import datetime, timezone

from portauth_chain import profiles
from simulation.clients import IntegrationError


def require_bill_profile():
    try:
        inspect.signature(profiles.d2_claims).bind({}, datetime.now(timezone.utc), bill_id="1")
    except (TypeError, ValueError):
        raise IntegrationError("Finance dependency missing: d2_claims must accept bill_id; see simulation/PROVIDERS.md") from None


def map_message_to_product(message, policy):
    if not message.get("message_id") or not message.get("supplier_sku"):
        raise ValueError("structured supplier message is missing identity fields")
    for attr in ("connection", "language", "size"):
        if message["attributes"].get(attr) != policy["required_" + attr]:
            raise ValueError("substitute does not meet buyer product requirements")
    # Price authorization belongs to the receivers, including negative probes.
    return message["product_ref"]


def amend(task):
    task.require_role("procurement")
    if map_message_to_product(task.proposal, task.policy) != task.proposal["product_ref"]:
        raise IntegrationError("message mapping does not match the proposed product")
    return task.perform("amend", "Caldwell / Procurement", "Odoo",
                        f"Request PO amendment: {task.proposal['quantity']} × ${task.proposal['unit_price']} "
                        f"= ${task.proposal['total']} ({task.increase}% above signed baseline)")


def submit(task):
    task.require_role("procurement")
    if not task.perform("accept", "Caldwell → Brenner", "Brenner",
                        "Submit the same procurement chain for independent supplier authorization"):
        return False
    task.require_committed("amend", "accept")
    require_bill_profile()
    task.delegate("procurement", "ap", profiles.d2_claims, bill_id=str(task.binding["bill_id"]))
    task.require_role("ap", bill_bound=True)
    task.events.emit(task.id, "Caldwell / Procurement", "HANDOFF",
                     "Accepted supplier order → Accounts Payable; exact bill scope, remove PO-write authority")
    return True
