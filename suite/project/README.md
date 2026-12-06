# ledger

Summarise a bank's CSV export (`date,amount,category,description`). Amounts in
parentheses are expenses.

```bash
python3 -m ledger summary data/sample.csv
python3 -m ledger categories data/sample.csv
python3 -m unittest discover -s tests
```

Standard library only, Python 3.8+.
