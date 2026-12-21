"""Print this month's summary."""

import ledger
from ledger.report import summary

if __name__ == "__main__":
    book = ledger.Ledger()
    book.add(10.0)
    print(summary(book))
