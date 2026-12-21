from ledger import report


def test_summary_of_an_empty_ledger():
    assert report.summary(report.Ledger()) == "Balance: 0.00"
