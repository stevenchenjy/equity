# Equity Research — Core Allocation Policy

## Approved index core

SPY and QQQM share a single index-core allocation under the October 19, 2026
membership approval. The [December 11 household policy](allocation_policy.md)
sets a **15% combined minimum and baseline target** and an **85% aggregate
individual-stock target and ceiling**. Cash target and mandatory reserve are
zero. There is no fixed single-stock cap. Read the selected
[configuration](active_production_config.json) for actual settings. Historical
account fields cannot select policy.

For current household sizing, `household_planning.marked_allocation` uses
the reconciled Chase ledger and the retained Moomoo observation, replacing
observed Moomoo position values with the same session's canonical marks. Add
separately recorded external assets once. Do not count a transfer at both ends.
The combined core percentage is

`100 × (total SPY shares × SPY close + total QQQM shares × QQQM close) / marked household value`

Use each fund's own validated price. An unheld fund contributes zero. Keep
account-specific weights distinct from household exposure. Missing evidence,
conflicting inventory or mismatched marks can block sizing independently of
the approved percentages. Household headroom cannot fund an account's order.

SPY remains the broad-market benchmark. Assess QQQM's growth concentration
and overlap with direct holdings separately. Count direct holdings once in
their own sleeve. Other funds do not automatically qualify as core.
`broad_core` remains the compatibility identifier for this approved purpose.

Stock sizing preserves room for the combined minimum. Whole-share rounding
may cross the floor when the remaining evidence, funds and aggregate checks
pass. Merely exceeding the floor does not trigger a trim.

Approval does not prescribe equal fund weights, a separate QQQM cap, automatic
rebalancing or a sale of SPY. A proposed substitution must state both legs,
whole-share quantities, current price conditions, resulting combined core and
individual-stock weights, cash use, overlap and its investment rationale.
Projected sale proceeds are a scenario, not a recorded fill or verified funds.
No replacement purchase is assumed executed merely because a sale is proposed.

Targets are planning constraints, not automatic purchase instructions.

## Cash-Deployment Decision

1. `retain_cash_fallback`: selected whenever refreshed core evidence fails.
2. `core_starter_whole_share_review`: at most one whole share per review,
   bounded by the combined current core gap, deployable cash, range-position
   gate, and configured reserve. This existing starter path is not an automatic
   multi-leg rotation instruction.

An approved fund's starter requires its own market quality `ok`, technical-entry
score at least `5.0`, a 52-week-range percentile no higher than `95`, maintenance
inactive, valid current account state, post-allocation compliance, and independent
human confirmation. ETF valuation is labeled not applicable rather than missing
because the individual-company EV/revenue model is not the relevant
index-allocation test.

The individual-stock conviction score is not a core gate: its company earnings
and EV/revenue components are structurally not applicable to these index ETFs.
Core market/entry evidence and portfolio-allocation constraints are tested
directly instead. QQQM's approval does not waive its own liquidity, market-quality,
entry, overlap or whole-share checks and does not change tactical risk budgets.

While the C9 maintenance inhibit is active, the starter is `blocked_maintenance`.
Availability of cash alone never selects an ETF review.
