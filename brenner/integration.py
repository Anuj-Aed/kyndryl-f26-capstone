"""Person 1 adapters: supplier half only; never infer Caldwell payment/evidence."""
from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3

from brenner.state import identifier, money


def vendor_request(action, binding, proposal, chain):
    """Return JSON body. Existing LiveBackend adds the unchanged chain/key headers.

    Requires brenner_offer_id; remit additionally requires brenner_payment_ref
    and brenner_bill_ref from an observed, registered payment, never a forecast.
    Proposal/chain do not determine authoritative supplier values.
    """
    if action not in {"accept", "remit"}:
        raise ValueError("unknown supplier action")
    body = dict(namespace=binding["namespace"], po_ref=binding["po_ref"],
                line_id=str(binding["line_id"]), offer_id=binding["brenner_offer_id"])
    if action == "remit":
        body.update(payment_ref=binding["brenner_payment_ref"], bill_ref=binding["brenner_bill_ref"])
    for value in body.values():
        identifier(value)
    return body


@contextmanager
def read_db(path):
    db = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    try:
        yield db
    finally:
        db.close()


def snapshot(path, binding):
    with read_db(path) as db:
        row = db.execute("SELECT * FROM supplier WHERE namespace=?", (binding["namespace"],)).fetchone()
    if not row:
        raise ValueError("unknown supplier namespace")
    data = json.loads(row["data"])
    total = money(data["unit_price"]) * data["quantity"]
    return dict(order_count=row["accepted"], remittance_count=row["remitted"],
                supplier_total=f"{total if row['accepted'] else 0:.2f}",
                remittance_total=f"{total if row['remitted'] else 0:.2f}")


def resolve_action(path, action, binding, key, http_status, body):
    if action not in {"accept", "remit"}:
        raise ValueError("not a Brenner action")
    with read_db(path) as db:
        row = db.execute("SELECT response,action FROM attempts WHERE namespace=? AND key=? ORDER BY id DESC LIMIT 1",
                         (binding["namespace"], key)).fetchone()
    if not row:
        raise ValueError("no native supplier evidence")
    if row["action"] != action:
        raise ValueError("native evidence belongs to another supplier action")
    result = json.loads(row["response"])
    if isinstance(body, dict) and any(k in body and body[k] != result[k] for k in result):
        raise ValueError("HTTP body disagrees with native supplier evidence")
    if (http_status == 200) != (result["status"] == "PERMIT"):
        raise ValueError("HTTP result disagrees with stored supplier outcome")
    return result


def export_evidence(path, binding, *, audit_fetch=None):
    """Native local decisions plus optional real engine exports (never fabricated).

    audit_fetch(id) must retrieve Brenner's actual /audit/records/:id response.
    Without it, engine_exports_complete=False; this is not full W8 evidence.
    """
    with read_db(path) as db:
        rows = db.execute("SELECT * FROM attempts WHERE namespace=? ORDER BY id", (binding["namespace"],)).fetchall()
    logical, attempts, audit_ids = {}, [], set()
    for row in rows:
        result = json.loads(row["response"])
        logical[row["key"]] = dict(receiver="Brenner", idempotency_key=row["key"], action=row["action"], **result)
        attempts.append(dict(id=row["id"], action=row["action"], idempotency_key=row["key"], evaluated_audit_id=row["evaluated_audit_id"], **result))
        if row["evaluated_audit_id"]:
            audit_ids.add(row["evaluated_audit_id"])
    exports = {audit_id: audit_fetch(audit_id) for audit_id in sorted(audit_ids)} if audit_fetch else {}
    return dict(decisions=list(logical.values()), supplier_attempts=attempts,
                engine_exports=exports, engine_exports_complete=audit_fetch is not None)
