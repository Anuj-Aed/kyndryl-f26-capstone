from datetime import datetime, timezone

from portauth_chain.keys import load_private_jwk
from portauth_chain.tokens import decode_unverified, sign


def register(task):
    task.require_role("payments", bill_bound=True)
    task.require_committed("post")
    if task.scenario["credential_case"] == "expired_payment":
        task.wait_step(role='Negative probe', label='Expire the payment credential',
                       message='Prepare an expired leaf for the payment rejection demonstration.', kind='fixture')
        claims = decode_unverified(task.chain[-1])
        now = int(datetime.now(timezone.utc).timestamp())
        claims.update(iat=now - 30, nbf=now - 30, exp=now - 1)
        task.chain[-1] = sign(claims, load_private_jwk("ap", task.environ))
        task.events.emit(task.id, "Negative probe", "INFO", "Use an expired payment leaf; keep system clocks unchanged")
    return task.perform("pay", "Caldwell / Payments", "Odoo",
                        f"Register ${task.proposal['total']} payment from {task.proposal['journal_code']}")


def repeat(task):
    task.require_role("payments", bill_bound=True)
    task.require_committed("pay")
    return task.perform("pay_repeat", "Caldwell / Payments", "Odoo", "Repeat the exact payment with the SAME idempotency key; verify no duplicate")


def remit(task):
    task.require_role("payments", bill_bound=True)
    task.require_committed("pay")
    return task.perform("remit", "Caldwell → Brenner", "Brenner", "Send actual payment references using the same full four-credential chain")
