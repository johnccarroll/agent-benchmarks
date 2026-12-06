A user reports that `python3 -m ledger summary data/sample.csv` fails with
"expected 4 fields, got 5". The bank's export quotes any field that contains a
comma, including descriptions like "Dinner with Sam, Alex" and large amounts
like "(1,200.00)".

Fix the parser so quoted fields and thousands separators in amounts are read
correctly, keep rejecting lines that really have the wrong number of fields,
and add regression tests under `tests/`. Run the test suite before you finish.
