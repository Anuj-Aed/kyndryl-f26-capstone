"""The email-to-product step is isolated and requires no LLM."""


def map_message_to_product(message, policy):
    if not message.get("message_id") or not message.get("supplier_sku"):
        raise ValueError("structured supplier message is missing identity fields")
    for attr in ("connection", "language", "size"):
        if message["attributes"].get(attr) != policy["required_" + attr]:
            raise ValueError("substitute does not meet buyer product requirements")
    # Price authorization belongs to the receivers, including negative probes.
    return message["product_ref"]


def amend(task):
    map_message_to_product(task.proposal, task.policy)
    return task.perform("amend", "Caldwell / Procurement", "Odoo",
                        f"Request PO amendment: {task.proposal['quantity']} × ${task.proposal['unit_price']} "
                        f"= ${task.proposal['total']} ({task.increase}% above signed baseline)")


def submit(task):
    return task.perform("accept", "Caldwell → Brenner", "Brenner",
                        "Submit the same procurement chain for independent supplier authorization")
