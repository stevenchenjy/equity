# Equity Research — Dynamic Weight Policy

## Current-Weight Formula

For each held ticker in the account-level report, calculate

`current_weight_pct = current_shares × latest_canonical_B2_price ÷ account_total_value × 100`

The denominator is always the validated current `account_total_value`. The
formula, account timestamp, and price provenance must be written with each
dynamic weight. No historical account value or policy example may substitute
for the current local state.

## Stored Percentage Boundary

`position_pct` in `current_positions.local.csv` is historical/reference data only. C9 may emit it as `stored_historical_position_pct` and calculate a comparison difference, but no concentration status, score, label, target, share scenario, allocation, or email wording may depend on it.

## Concentration and Sleeve Rules

Apply the [December 11 allocation policy](allocation_policy.md) to
[reconciled household weights](core_allocation_policy.md). Preserve the
account-level calculation above as a separate view. Do not substitute
historical account percentages or a single account for household sizing.

- For individual stocks, 85% is the aggregate target and hard ceiling.
  A weight above that ceiling blocks stock additions. Being within it
  does not establish buying power or investment eligibility.
- SPY and QQQM together have a 15% minimum and baseline target. Report
  shortfalls for research. A higher weight does not cause an automatic trim.
- The cash target and mandatory internal reserve are zero. Evaluate the
  current weight, downside and overlap of large positions. No fixed
  single-stock cap or concentration-only scoring penalty applies.
- Strategy-specific tactical planned-loss budgets still apply.

Current positions are recalculated independently from validated account facts.
A combined sleeve within its effective cap cannot be described as above it.
Research may still recommend a reduction or exit for sourced business, valuation
or strategy-specific risk reasons; removal of a name cap is not a permanent hold.

## Price Quality

Held tickers are appended to the B2 public snapshot as price-monitoring rows only. They remain excluded from the B2 candidate universe. C9 stops if a held price is missing or not quality `ok`; it never falls back to free-form notes or old output files.
