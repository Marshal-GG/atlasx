from ledger.core import Ledger


def test_add():
    book = Ledger()
    book.add(2.0)
    assert book.entries == [2.0]


def test_balance():
    book = Ledger()
    book.add(2.0)
    book.add(3.0)
    assert book.balance() == 5.0
