Money in this codebase is stored as `float`, which causes rounding errors (two
card fees of 0.10 and 0.20 add up to 0.30000000000000004 before rounding).
Change the whole codebase to integer cents:

- Rename `Transaction.amount` to `amount_cents`, an `int`.
- `parse_amount` returns an `int` number of cents and parses exactly, without
  ever going through `float`. "12.5" is 1250, "(0.10)" is -10, "$3" is 300.
  An amount with more than two decimal places raises `ParseError`.
- `monthly_totals` and `category_totals` return `int` cents.
- `format_money` takes `int` cents: `format_money(123450)` is "1,234.50" and
  `format_money(-5)` is "-0.05".
- No `float` may remain anywhere in `ledger/`.
- The output of every CLI command must stay exactly the same as before.

Update the existing tests to match and add tests for the new behaviour. Run the
test suite before you finish. Do not fix unrelated parser issues.
