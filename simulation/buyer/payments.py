from datetime import datetime, timezone

from portauth_chain.keys import load_private_jwk
from portauth_chain.profiles import d3_claims
from portauth_chain.tokens import decode_unverified, sign


def register(task):
    task.events.emit(task.id, "Caldwell / AP", "HANDOFF", "Posted bill → Payments; cap $8,000, journal BNK1, 30-minute window")
    task.delegate("ap", "payments", d3_claims)
    if task.scenario["credential_case"] == "expired_payment":
        claims = decode_unverified(task.chain[-1])
        now = int(datetime.now(timezone.utc).timestamp())
        claims.update(iat=now - 30, nbf=now - 30, exp=now - 1)
        task.chain[-1] = sign(claims, load_private_jwk("ap", task.environ))
        task.events.emit(task.id, "Negative probe", "INFO", "Use an expired payment leaf; keep system clocks unchanged")
    return task.perform("pay", "Caldwell / Payments", "Odoo",
                        f"Register ${task.proposal['total']} payment from {task.proposal['journal_code']}")


def repeat(task):
    return task.perform("pay_repeat", "Caldwell / Payments", "Odoo", "Repeat the exact payment with the SAME idempotency key; verify no duplicate")


def remit(task):
    return task.perform("remit", "Caldwell → Brenner", "Brenner", "Send actual payment references using the same full four-credential chain")
