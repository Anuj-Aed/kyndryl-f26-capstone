from datetime import datetime, timezone

from portauth_chain.keys import load_private_jwk
from portauth_chain.tokens import decode_unverified, sign


def register(task):
    task.require_role("payments", bill_bound=True)
    task.require_committed("post")
    if task.scenario["credential_case"] == "expired_payment":
        task.wait_step(role='Demo setup', label='Test an expired permission',
                       message="For this test, replace Payments' permission with one that has already expired. The next request will test whether Caldwell blocks it. The system clock stays unchanged.", kind='fixture')
        from agents.delegation_client import is_configured
        if is_configured("ap", task.environ):
            from agents.delegation_client import expire_payment_fixture
            task.chain = expire_payment_fixture(task.chain, environ=task.environ)
        else:
            claims = decode_unverified(task.chain[-1])
            now = int(datetime.now(timezone.utc).timestamp())
            claims.update(iat=now - 30, nbf=now - 30, exp=now - 1)
            task.chain[-1] = sign(claims, load_private_jwk("ap", task.environ))
        task.events.emit(task.id, "Demo setup", "INFO", "Payments now holds an expired permission for this test. Caldwell will check its expiry when payment is requested.")
    return task.perform("pay", "Caldwell / Payments", "Odoo")


def repeat(task):
    task.require_role("payments", bill_bound=True)
    task.require_committed("pay")
    return task.perform("pay_repeat", "Caldwell / Payments", "Odoo")


def remit(task):
    task.require_role("payments", bill_bound=True)
    task.require_committed("pay")
    return task.perform("remit", "Caldwell → Brenner", "Brenner")
