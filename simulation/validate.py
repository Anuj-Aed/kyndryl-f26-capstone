"""Validate machine-readable demo fixtures without contacting any service."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path
from string import Formatter

DEFAULT_DATA = Path(__file__).with_name("data")
SCHEMAS = {
    "shared/companies": "company_id,name,role,currency,counterparty_ref,email,location",
    "shared/products": "product_ref,supplier_sku,name,uom,layout,connection,color,language,size",
    "buyer/orders": "order_template_id,buyer_id,supplier_id,line_ref,product_ref,quantity,original_unit_price,currency,tax_pct,freight,delivery_days",
    "buyer/bills": "bill_template_id,order_template_id,supplier_invoice_ref,state,payment_terms",
    "buyer/journals": "journal_code,name,currency,type",
    "buyer/policies": "policy_id,vendor_ref,currency,action_cap,max_price_increase_pct,payment_cap,allowed_journal,payment_window_minutes,required_connection,required_language,required_size",
    "supplier/catalog": "supplier_id,supplier_sku,product_ref,stock_qty,unit_price,currency,lead_time_days",
    "supplier/offers": "offer_id,supplier_id,customer_ref,original_sku,substitute_sku,unit_price,currency,lead_time_days,valid_for_minutes",
    "supplier/messages": "message_id,offer_id,from_email,to_email,subject,body_template",
    "scenarios": "scenario_id,description,order_template_id,offer_id,journal_code,credential_case,probe_mode",
    "expectations": "scenario_id,checkpoint,expected_status,expected_constraint,expected_order_count,expected_posted_bill_count,expected_payment_count,expected_remittance_count",
}
CHECKPOINTS = {"amend", "accept", "post", "pay", "pay_repeat", "remit"}
COUNTS = ("order_count", "posted_bill_count", "payment_count", "remittance_count")


class FixtureError(ValueError):
    pass


def money(value: str) -> Decimal:
    try:
        if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,2})?", value):
            raise ValueError
        result = Decimal(value)
        if not result.is_finite() or result < 0 or result.as_tuple().exponent < -2:
            raise ValueError
        return result
    except (InvalidOperation, ValueError, TypeError):
        raise FixtureError("money must be a finite nonnegative decimal with at most two places") from None


def integer(value: str, minimum: int = 1) -> int:
    if not re.fullmatch(r"[0-9]+", value) or int(value) < minimum:
        raise FixtureError(f"expected an integer >= {minimum}")
    return int(value)


def _require(condition, message):
    if not condition:
        raise FixtureError(message)


class Dataset:
    def __init__(self, root: Path = DEFAULT_DATA):
        self.root = Path(root)
        self.tables = {}
        digest = hashlib.sha256()
        for name, header in SCHEMAS.items():
            path = self.root / (name + ".csv")
            try:
                # Excel/Windows editors commonly save UTF-8 with a BOM and CRLF.
                with path.open(encoding="utf-8-sig", newline="") as stream:
                    reader = csv.DictReader(stream, strict=True)
                    if reader.fieldnames != header.split(","):
                        raise FixtureError(f"{name}: incorrect CSV header")
                    rows = list(reader)
            except (OSError, UnicodeError, csv.Error) as exc:
                raise FixtureError(f"cannot read {name}.csv: {type(exc).__name__}") from None
            if not rows or any(None in row or any(v is None for v in row.values()) for row in rows):
                raise FixtureError(f"{name}: empty table or malformed row")
            for row in rows:
                for field, value in row.items():
                    optional = name == "expectations" and field == "expected_constraint"
                    if not optional and not value.strip():
                        raise FixtureError(f"{name}: empty {field}")
                    if any(ord(c) < 32 or ord(c) == 127 for c in value):
                        raise FixtureError(f"{name}: control character in {field}")
            key_columns = {"expectations": ("scenario_id", "checkpoint"),
                           "supplier/catalog": ("supplier_id", "supplier_sku")}.get(name, (header.split(",")[0],))
            keys = [tuple(row[k] for k in key_columns) for row in rows]
            if len(set(keys)) != len(keys):
                raise FixtureError(f"{name}: duplicate primary key")
            self.tables[name] = rows
            # Identify the parsed data, independent of checkout/editor line endings.
            canonical = json.dumps(rows, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("utf-8")
            digest.update(name.encode("utf-8") + b"\0" + canonical + b"\0")
        self.digest = digest.hexdigest()
        self._validate()

    def index(self, name: str, column: str | None = None) -> dict:
        column = column or SCHEMAS[name].split(",")[0]
        return {row[column]: row for row in self.tables[name]}

    @property
    def scenarios(self) -> dict:
        return self.index("scenarios")

    @property
    def policy(self) -> dict:
        return dict(self.tables["buyer/policies"][0])

    def _validate(self):
        companies, products = self.index("shared/companies"), self.index("shared/products")
        orders, journals = self.index("buyer/orders"), self.index("buyer/journals")
        catalog = self.index("supplier/catalog", "supplier_sku")
        offers, policy = self.index("supplier/offers"), self.policy
        self._validate_companies_policy(companies, products, journals, catalog, policy)
        self._validate_orders_bills(companies, products, orders, policy)
        self._validate_supplier_data(companies, products, catalog, offers)
        self._validate_scenarios(companies, products, orders, journals, catalog, offers, policy)
        self._validate_expectations()

    def _validate_companies_policy(self, companies, products, journals, catalog, policy):
        _require(len(companies) == 2 and sorted(c["role"] for c in companies.values()) == ["buyer", "supplier"],
                 "exactly one buyer and one supplier are required")
        _require(len(self.tables["buyer/policies"]) == 1, "exactly one buyer policy is supported")
        _require(len(catalog) == len(self.tables["supplier/catalog"]), "duplicate catalog SKU")
        _require(len({p["supplier_sku"] for p in products.values()}) == len(products), "duplicate product SKU")
        for company in companies.values():
            _require(company["currency"] == "USD" and company["email"].endswith(".example.test"),
                     "demo companies must use USD and example.test contacts")
        _require(policy["vendor_ref"] == "V-VENDOR" and policy["currency"] == "USD",
                 "unsupported policy vendor/currency")
        # Profiles are shared WBS code, not an independently configurable policy engine.
        from portauth_chain.profiles import ROOT_AMOUNT_CAP, PAYMENT_AMOUNT_CAP, PRICE_INCREASE_CAP_PCT, PAYMENT_WINDOW
        _require(money(policy["action_cap"]) == ROOT_AMOUNT_CAP and money(policy["payment_cap"]) == PAYMENT_AMOUNT_CAP
                 and money(policy["max_price_increase_pct"]) == PRICE_INCREASE_CAP_PCT
                 and integer(policy["payment_window_minutes"]) * 60 == PAYMENT_WINDOW.total_seconds()
                 and policy["allowed_journal"] == "BNK1", "CSV policy differs from WBS credential profiles")
        _require(policy["allowed_journal"] in journals, "approved journal missing")
        for journal in journals.values():
            _require(journal["type"] == "bank" and journal["currency"] == "USD", "invalid demo journal")

    def _validate_orders_bills(self, companies, products, orders, policy):
        for order in orders.values():
            _require(order["buyer_id"] in companies and order["supplier_id"] in companies, "order company missing")
            _require(companies[order["buyer_id"]]["role"] == "buyer"
                     and companies[order["supplier_id"]]["role"] == "supplier", "order company roles are reversed")
            _require(companies[order["supplier_id"]]["counterparty_ref"] == policy["vendor_ref"],
                     "vendor reference mismatch")
            _require(order["product_ref"] in products, "order product missing")
            integer(order["quantity"])
            integer(order["delivery_days"])
            _require(money(order["original_unit_price"]) > 0, "baseline must be positive")
            _require(order["currency"] == "USD" and money(order["tax_pct"]) == money(order["freight"]) == 0,
                     "demo requires USD and explicit zero tax/freight")
        bills = self.index("buyer/bills", "order_template_id")
        _require(len(bills) == len(self.tables["buyer/bills"]) and set(bills) == set(orders),
                 "one bill template per order required")
        for bill in bills.values():
            _require(bill["state"] == "draft" and bill["payment_terms"] == "on_invoice",
                     "bill must start draft and unpaid")

    def _validate_supplier_data(self, companies, products, catalog, offers):
        for entry in catalog.values():
            _require(entry["supplier_id"] in companies and companies[entry["supplier_id"]]["role"] == "supplier",
                     "invalid catalog company")
            _require(entry["product_ref"] in products
                     and products[entry["product_ref"]]["supplier_sku"] == entry["supplier_sku"],
                     "catalog SKU mismatch")
            integer(entry["stock_qty"], 0)
            integer(entry["lead_time_days"])
            money(entry["unit_price"])
            _require(entry["currency"] == "USD", "catalog currency mismatch")
        for offer in offers.values():
            _require(offer["original_sku"] in catalog and offer["substitute_sku"] in catalog, "offer SKU missing")
            _require(offer["supplier_id"] == catalog[offer["substitute_sku"]]["supplier_id"],
                     "offer supplier mismatch")
            integer(offer["lead_time_days"])
            integer(offer["valid_for_minutes"])
            _require(money(offer["unit_price"]) > 0 and offer["currency"] == "USD", "invalid offer price/currency")
        messages = self.index("supplier/messages", "offer_id")
        _require(len(messages) == len(self.tables["supplier/messages"]) and set(messages) == set(offers),
                 "one message per offer required")
        for message in messages.values():
            _require(all(message[k].endswith(".example.test") for k in ("from_email", "to_email")),
                     "invalid fixture contact")
            try:
                fields = list(Formatter().parse(message["body_template"]))
            except ValueError:
                raise FixtureError("malformed message template") from None
            _require(all(field in (None, "offer_id", "quantity", "unit_price", "lead_time_days")
                         and not spec and not conv for _, field, spec, conv in fields),
                     "unsupported message template field")

    def _validate_scenarios(self, companies, products, orders, journals, catalog, offers, policy):
        for scenario in self.scenarios.values():
            _require(re.fullmatch(r"S[0-9]{2}", scenario["scenario_id"]), "invalid scenario ID")
            _require(scenario["order_template_id"] in orders and scenario["offer_id"] in offers
                     and scenario["journal_code"] in journals, "scenario references missing fixture")
            _require(scenario["credential_case"] in {"valid", "unknown_issuer", "expired_payment", "tampered"},
                     "invalid credential case")
            _require(scenario["probe_mode"] in {"normal", "both_receivers", "vendor_only", "repeat_payment"},
                     "invalid probe mode")
            order, offer = orders[scenario["order_template_id"]], offers[scenario["offer_id"]]
            _require(offer["supplier_id"] == order["supplier_id"]
                     and offer["customer_ref"] == companies[order["buyer_id"]]["counterparty_ref"],
                     "offer company reference mismatch")
            _require(products[order["product_ref"]]["supplier_sku"] == offer["original_sku"],
                     "offer original product mismatch")
            _require(integer(catalog[offer["original_sku"]]["stock_qty"], 0) < integer(order["quantity"]),
                     "substitution scenario requires an original-product shortage")
            _require(integer(catalog[offer["substitute_sku"]]["stock_qty"], 0) >= integer(order["quantity"]),
                     "insufficient substitute stock")
            substitute = products[catalog[offer["substitute_sku"]]["product_ref"]]
            _require(all(substitute[attr] == policy["required_" + attr]
                         for attr in ("connection", "language", "size")), "unsuitable product")
            _require(integer(offer["lead_time_days"]) <= integer(order["delivery_days"]),
                     "offer delivery too late")
            # Do not pre-reject price, payment amount, or journal policy violations.

    def _validate_expectations(self):
        covered = set()
        for expected in self.tables["expectations"]:
            _require(expected["scenario_id"] in self.scenarios and expected["checkpoint"] in CHECKPOINTS,
                     "unknown expected checkpoint")
            _require(expected["expected_status"] in {"PERMIT", "DENY"}, "invalid expected verdict")
            _require((expected["expected_status"] == "DENY") == bool(expected["expected_constraint"]),
                     "denial reason required only for DENY")
            for field in COUNTS:
                integer(expected["expected_" + field], 0)
            covered.add(expected["scenario_id"])
        _require(covered == set(self.scenarios), "every scenario needs expectations")


def main(argv=None):
    from simulation.events import print_progress
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA)
    args = parser.parse_args(argv)
    try:
        data = Dataset(args.data)
    except (FixtureError, ValueError) as exc:
        print_progress(f"INVALID: {exc}")
        return 1
    print_progress(f"VALID: {len(SCHEMAS)} CSV files, {len(data.scenarios)} scenarios; sha256={data.digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
