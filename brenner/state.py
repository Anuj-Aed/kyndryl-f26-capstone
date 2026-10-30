"""SQLite supplier state; administrative seeding requires trusted filesystem access."""
from contextlib import contextmanager
from decimal import Decimal
import json
from pathlib import Path
import re
import sqlite3


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", value):
        raise ValueError("invalid reference")
    return value


def money(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,2})?", value):
        raise ValueError("invalid monetary value")
    return Decimal(value)


class Store:
    def __init__(self, path, capability):
        self.path = Path(path)
        self.__capability = capability
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.transaction() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS supplier (
                    namespace TEXT PRIMARY KEY, data TEXT NOT NULL,
                    accepted INTEGER NOT NULL DEFAULT 0, remitted INTEGER NOT NULL DEFAULT 0,
                    payment TEXT);
                CREATE TABLE IF NOT EXISTS receipts (
                    namespace TEXT NOT NULL, key TEXT NOT NULL, fingerprint TEXT NOT NULL,
                    response TEXT NOT NULL, PRIMARY KEY(namespace,key));
                CREATE UNIQUE INDEX IF NOT EXISTS supplier_resource ON supplier
                    (json_extract(data, '$.po_ref'), json_extract(data, '$.line_id'));
                CREATE TABLE IF NOT EXISTS attempts (
                    id INTEGER PRIMARY KEY, namespace TEXT NOT NULL, key TEXT NOT NULL,
                    response TEXT NOT NULL, evaluated_audit_id TEXT, action TEXT);
            ''')
            if "action" not in {r[1] for r in db.execute("PRAGMA table_info(attempts)")}:
                db.execute("ALTER TABLE attempts ADD COLUMN action TEXT")

    @contextmanager
    def transaction(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def supplier(self, db, namespace):
        return db.execute("SELECT * FROM supplier WHERE namespace=?", (namespace,)).fetchone()

    def receipt(self, db, namespace, key):
        return db.execute("SELECT * FROM receipts WHERE namespace=? AND key=?", (namespace, key)).fetchone()

    def record_attempt(self, db, namespace, key, result, audit_id, action):
        db.execute("INSERT INTO attempts(namespace,key,response,evaluated_audit_id,action) VALUES (?,?,?,?,?)",
                   (namespace, key, json.dumps(result), audit_id, action))

    def save_receipt(self, db, namespace, key, fingerprint, result):
        db.execute("INSERT INTO receipts VALUES (?,?,?,?)", (namespace, key, fingerprint, json.dumps(result)))

    def mutate(self, capability, namespace, action, body, *, db=None):
        if capability is not self.__capability or capability is None or db is None:
            raise PermissionError("supplier writes require receiver authorization")
        column = {"accept": "accepted", "remit": "remitted"}[action]
        db.execute(f"UPDATE supplier SET {column}=1 WHERE namespace=?", (namespace,))


class SupplierAdmin:
    """Person 1 setup helpers. Never exposed as an HTTP business-write API."""
    def __init__(self, path):
        self.store = Store(path, object())

    def seed(self, data):
        expected = {"namespace", "po_ref", "line_id", "offer_id", "original_price", "unit_price",
                    "quantity", "currency", "vendor_ref", "customer_ref"}
        if not isinstance(data, dict) or set(data) != expected:
            raise ValueError("supplier seed fields do not match schema")
        for key in expected - {"original_price", "unit_price", "quantity"}:
            identifier(data[key])
        if (data["currency"] != "USD" or data["vendor_ref"] != "V-VENDOR"
                or data["customer_ref"] != "C-CALDWELL" or type(data["quantity"]) is not int
                or not 1 <= data["quantity"] <= 100000 or money(data["original_price"]) <= 0
                or money(data["unit_price"]) <= 0):
            raise ValueError("unsupported supplier seed")
        with self.store.transaction() as db:
            db.execute("INSERT INTO supplier(namespace,data) VALUES (?,?)",
                       (data["namespace"], json.dumps(data, sort_keys=True)))

    def record_payment(self, namespace, payment_ref, bill_ref, amount, currency, journal_code):
        for value in (namespace, payment_ref, bill_ref, currency, journal_code):
            identifier(value)
        money(amount)
        with self.store.transaction() as db:
            row = db.execute("SELECT * FROM supplier WHERE namespace=?", (namespace,)).fetchone()
            if not row or not row["accepted"]:
                raise ValueError("payment requires an accepted order")
            data = json.loads(row["data"])
            if currency != data["currency"] or money(amount) != money(data["unit_price"]) * data["quantity"]:
                raise ValueError("payment does not match accepted order")
            payment = dict(payment_ref=payment_ref, bill_ref=bill_ref, amount=amount,
                           currency=currency, journal_code=journal_code)
            encoded = json.dumps(payment, sort_keys=True)
            if row["payment"] and row["payment"] != encoded:
                raise ValueError("observed payment cannot be replaced")
            db.execute("UPDATE supplier SET payment=? WHERE namespace=?", (encoded, namespace))
