"""A summary of a ledger."""

from .core import Ledger, format_amount


def summary(ledger: Ledger) -> str:
    return f"Balance: {format_amount(ledger.balance())}"
