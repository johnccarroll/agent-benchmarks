Add a `budget` command to the ledger CLI.

Usage: `python3 -m ledger budget FILE LIMITS`, where LIMITS is a JSON file
mapping a category name to a monthly spending limit in dollars, for example
`{"groceries": 150, "dining": 100}`.

- Put the logic in a new module `ledger/budget.py` with a function
  `over_budget(transactions, limits)` that returns a list of
  `(month, category, spent, limit)` tuples, one for each month and category
  whose expenses exceed the limit. `month` is `YYYY-MM`, `spent` and `limit`
  are positive numbers rounded to 2 decimals. Sort by month, then category.
  Categories missing from LIMITS are ignored. Category names in LIMITS match
  case-insensitively.
- The command prints one line per entry, in that order:
  `YYYY-MM  category  spent 1,234.56  limit 1,000.00`, using the existing
  `format_money` for both amounts. It exits 1 if anything is over budget.
  Otherwise it prints `all within budget` and exits 0.
- A LIMITS file that is missing or not valid JSON prints a message starting
  with `error:` to stderr and exits 2.
- Add tests for the new module and the command under `tests/`, and run the
  test suite before you finish.

`data/sample.csv` has a known parsing problem that is being fixed separately;
do not change the parser. Use your own test data.
