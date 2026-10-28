"""Explain observed supplier state without manufacturing an acknowledgment."""


def describe(snapshot):
    return (f"Brenner ledger: {snapshot['order_count']} accepted order(s), "
            f"{snapshot['remittance_count']} remittance(s); "
            f"Caldwell: {snapshot['posted_bill_count']} posted bill(s), "
            f"{snapshot['payment_count']} payment(s)")
