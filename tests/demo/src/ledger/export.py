"""A ledger as CSV."""

from . import core


def to_csv(ledger: core.Ledger) -> str:
    return "\n".join(format_amount(entry) for entry in ledger.entries)


def format_amount(amount: float) -> str:
    return f"{amount:.2f}".rstrip("0")
