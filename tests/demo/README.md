# Ledger

A small repository that the atlas's tests ask questions of. Nothing here is run.

A [`Ledger`](src/ledger/core.py) holds entries; `Ledger.balance()` adds them up, and
`ledger.report` writes a summary of them.  Amounts are written by `format_amount`.

The [guide](docs/guide.md) says more.
