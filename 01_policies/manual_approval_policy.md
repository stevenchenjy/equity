# Manual Approval Policy

This policy governs human approval of **main Equity** plans. It preserves
the [brokerage boundary](brokerage_boundary.md). The separate Moomoo Pilot
executes under its own authorization. This checklist cannot modify it.

## Approval Boundary

- Every main Equity trade requires human approval and manual execution outside this workflow.
- Approval must happen after the memo, red-team note, risk calculation, and checklist are complete.
- A script output, AI response, watchlist label, or trade plan is not approval.
- Approval records should avoid sensitive information. Do not store broker logins, account passwords, bank data, card data, API keys, session cookies, or private tokens.

## Required Before Approval

- Completed company memo.
- Completed red-team note or bear-case review.
- Completed risk calculation.
- Confirmed cash-account fit.
- Limit-order plan.
- Stop price, target price, invalidation point, holding period plan, and exit rule.
- Source links from primary or reliable sources.

## Out Of Scope

- Live order placement by Codex or scripts.
- Brokerage API connections.
- Automatic trading.
- Margin, options, short selling, and OTC penny stocks.
