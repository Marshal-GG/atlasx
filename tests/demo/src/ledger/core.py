"""The ledger itself."""

RATE = 0.2


class Ledger:
    """Amounts added up."""

    entries: list[float]

    def __init__(self) -> None:
        self.entries = []

    def add(self, amount: float) -> None:
        self.entries.append(amount)

    def balance(self) -> float:
        return sum(self.entries)


def format_amount(amount: float) -> str:
    return f"{amount:.2f}"
