# Equity Research — Account-State Policy

Account planning authority now follows [the October 9 owner-approved local-record policy](account_record_authority.md). When its private approval is active, use local cash, holdings and known order commitments for conditional manual plans. Do not request a fresh broker snapshot solely for age, completeness flags or estimated-cash labels; preserve those facts as execution checks. Actual arithmetic/order/feedback contradictions and company/strategy requirements remain effective.

## Canonical Inputs

- Shares, entry date, entry price, thesis, horizon, and invalidation context: `05_risk_and_positions/current_positions.local.csv`.
- Reported account-total reference, prior value, external cash, available cash, reserve, horizon and policy metadata: gitignored `05_risk_and_positions/current_account_state.local.json`.
- Current prices and provenance: `03_source_data/equity_research/market_data_snapshot.csv`.
- Current public research evidence: controlled C5 packet fields; portfolio-fit fields from the old packet are not authoritative.

Generated portfolio calculations are in `05_risk_and_positions/generated/current/`.
Private prior versions are retained by hash in
`11_archive/portfolio_versions.local/`. Archives are audit evidence only and
cannot replace a missing or invalid current input. The daily refresh snapshots
current portfolio files at its boundary; managed writers save changed
predecessors before replacement. See `05_risk_and_positions/README.md` for
direct manual edits.

After an accepted account update, also verify historical plan-source bindings
as described in [account intake](feedback_intake.md#historical-plan-sources-after-account-changes).
An explicit registered resolution may establish the exact source of an older
plan using retained bytes; it never substitutes those bytes for current account
truth or renews that plan. Predecessor archival alone is not this registration.

## Runtime State

No dollar amount, share count, or position weight in this policy is current
account truth. The account-level total is
`cash_available + sum(current shares × canonical close)`. The reported account-total field is a reconciliation
reference. Contribution-history fields remain provenance and can never become
the current calculation denominator.

## Validation

The account JSON must contain the required C9 fields and only supported
optional fields. Validate it with `account_common.validate_account_state`.
Use finite non-negative numbers and a timezone-aware `last_updated`. Keep
reserved cash at or below available cash and target weights totaling 100%.
Contribution-history fields need not equal current equity after market movement,
cash flows, or fees and are never silently rewritten to force equality.

Current positions require positive shares. Each held ticker requires exactly one
canonical B2 row with a positive price, `data_quality_label=ok`, source, and
timestamp. Each proposed SPY or QQQM entry also requires that fund's own validated
row. A missing nonheld candidate price prevents that candidate's entry review;
it must not invalidate another fund's verified holding or create an account-wide
blocker. The separate market-provider benchmark preflight remains unchanged.

Reported cash plus current holdings may differ from the last reported total because holdings are repriced while cash is manually maintained. C9 always exposes the difference and labels a material mismatch as a stale reported-total reference; sizing continues from cash plus current holdings. A missing or invalid cash/share input still fails closed.

If the local account file is absent, production fails closed. It never creates a dated example balance or silently invents a current account total.

## Effective research allocation and risk limits

Use the selected [active configuration](active_production_config.json) and
[allocation policy](allocation_policy.md). Private account fields must pass
the policy checks but cannot override the selected settings. The December 11
household version sets `core_minimum_pct` and `core_target_pct` to 15 for SPY
and QQQM together. `active_target_pct` and
`research_risk_limits.active_stock_hard_cap_pct` are 85 in aggregate. Both
single-stock caps are `null`, which disables the fixed name limit. Never
coerce that value to zero, revive an old cap or invent missing settings.

The cash target and mandatory internal reserve are zero. Preserve historical
account observations and do not assume a deposit, outside reserve or buying
power. The [household calculation](core_allocation_policy.md) includes both
accounts and separately recorded outside assets once for strategic weights.
Account-specific spending still depends on actual funds and commitments.
Check household reconciliation separately from local-ledger approval and
keep any blocker visible. A policy receipt alone cannot establish funding.

Private financial records retain their actual historical values and timestamps.
Effective policy overrides apply to research consumers without making those
records a fresh account observation. Controlled migration of policy metadata
must preserve cash, shares, orders, fills, source evidence and predecessor history.

Research weights, exact-action plans, cash plans, candidate sizing, research
questions and evidence packets use `load_research_account_state()`. Raw
financial validation, snapshots, confirmed-execution reconciliation and writers
continue to use `load_account_state()`. The overlay never changes cash, shares,
account timestamps, the NAV denominator, or account/snapshot hashes. Generated
weight/summary rows and the evidence packet expose the effective caps.

After a separately selected overlay is activated, rebuild all downstream
portfolio and decision artifacts together from the same dated cached inputs.
An old report does not become current simply because configuration changed.

## Manual UI valuation bootstrap

`update_manual_account.py --valuation-snapshot PATH` can record a complete,
explicitly observed manual cash/share snapshot before a newly held symbol has
canonical public prices. The local CSV must contain exactly `ticker`,
`last_price`, `valuation_basis`, `data_source` and `data_timestamp`; every
positive-share position must appear once, prices must be finite and positive,
the basis must be `manual_ui_observation`, and sourced timestamps must be
timezone-aware observations from the current local date. No broker connection
is made by the updater.

The marks value only the reported account-total reference. A private archived
copy and SHA-256 are bound into the existing owner snapshot receipt alongside
before/after account and position hashes. This does not write the canonical B2
snapshot, fabricate Massive provenance, or waive any downstream price gate.
After recording the actual holdings, refresh their public price-only coverage
and regenerate account-aware outputs from validated canonical prices. Run this
sequence under the existing runtime lock. A failed public refresh leaves the
new manual truth recorded and research eligibility blocked, not falsely current.

## Privacy and Execution Boundary

The account file is gitignored and local-user-readable only. C9 does not read SMTP credentials, archived position files, broker accounts, or transaction systems. Every output is research planning for manual confirmation.
