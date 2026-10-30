"""Explain observed supplier state without manufacturing an acknowledgment."""
from simulation.narration import dollars


def count(number, noun):
    return f"{number} {noun}{'' if number == 1 else 's'}"


def describe(snapshot):
    return (f"Brenner has accepted {count(snapshot['order_count'], 'order')} and received "
            f"{count(snapshot['remittance_count'], 'payment notice')}. "
            f"Caldwell has finalized {count(snapshot['posted_bill_count'], 'bill')} and recorded "
            f"{count(snapshot['payment_count'], 'payment')}. "
            f"The bill's outstanding balance is {dollars(snapshot['bill_residual'])}.")
