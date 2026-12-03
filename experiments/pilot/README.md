# Equity limited live pilot

The owner's December 2, 2026 conditional authorization applies to this isolated Moomoo cash pilot. The production holdings ledger and the frozen prospective experiments have their own accounts and rules. The pilot accepts only ordinary stocks and non-inverse, unleveraged ETFs with verified US market, product and execution evidence. The original policy forbidding live orders continues to govern the production strategy, research collectors and shadow portfolios.

## Activation and execution

Each strategy must accumulate 20 prospective trading sessions and five completed simulated trades of its own. Its full after-cost return must be positive, meet or exceed its matched benchmark, and its maximum prospective drawdown must stay below 10%. A fully executed simulated order counts once. Partial executions and unrelated benchmark trades cannot be pooled. Account, execution, accounting and risk checks must pass, including reconciliation of simulated fills and tests against the installed execution interface. The private readiness report shows every gate for each strategy.

The frozen portfolios record executions at the regular close. The authorized broker interface accepts regular-session DAY limit orders. Auction-specific performance cannot establish the live payoff of a resting DAY order. The native Equity cash-limit rule therefore has a separately measured prospective execution record, starting from new original signed instructions, with its own cash, costs, fills, benchmark and high-water mark. Eligible orders preserve the native limit, size bound, instrument, rationale and expiry. The pilot uses whole shares and skips an order whose minimum share exceeds the cap.

At inception, cash set aside for the pilot is bounded by $250, 5% of verified Moomoo NAV and available cash. Later deposits, gains and household funds cannot raise the authorization. The $100 order limit includes the fee reserve on purchases. A sell limit sets a minimum execution price, so favorable price improvement can increase actual sale proceeds. The pilot sells only its own reconciled holdings, reserves working orders, checks settled cash and verifies current position and price evidence before submission. Each fill carries its source decision, fees, remaining shares and marked position value. Unknown submission outcomes remain reserved until broker evidence identifies them.

The minute monitor reconciles working orders, refreshes marks and checks suspensions while the Mac and user launchd session are available. A 10% pilot drawdown suspends purchases and permits verified risk-reducing exits. Missing critical evidence, stale prices, account discrepancies or an unresolved submission can suspend trading. The independent owner stop blocks new submissions and requests cancellation of working pilot purchases when the broker is reachable. Market halts, gaps, broker outages and fills already in flight can affect the actual exit price or timing.

The broker sign-in uses the owner's Moomoo consent page, one selected live account, and macOS Keychain. The live grant requests quote reads, account reads and trade writes. Any additional broker-mandated human authorization is handled through Moomoo. [Moomoo authorization](https://open.moomoo.com/mcp-docs/authentication) · [Moomoo order API](https://open.moomoo.com/api/trading/trade/place-order)

The native pilot counts a full prospective session when verified callbacks cover the regular open, every intervening interval and the regular or early close within five minutes. The scheduler runs each minute. Any recorded monitoring failure or closing valuation received at or after the next session's open leaves the session unscored. The private journal keeps the net return, maximum callback gap and first and last observation times for that session.

## Separate $20 operational pilot

On December 3 the owner authorized up to **$20** for an independent cash-funded execution pilot. The existing minute monitor checks it alongside the seven prospective strategies. A genuine current native decision must supply the symbol, direction, limit, quantity bound, rationale and expiration. The monitor reopens the original source and checks its withdrawal conditions. The broker must confirm the ordinary US stock or unleveraged ETF, market state, executable two-sided price, displayed size and available cash. Execution uses whole-share regular-session DAY limits. Fractional sizing is evaluated in the hypothetical account.

The accelerated sleeve can allocate at most $20 including buy-side fees and working purchases. It has its own cash, positions, high-water mark and 10% drawdown suspension. The original pilot keeps its 5% of verified NAV and $250 ceiling. Both share one account-level order journal, cash reservation checks and emergency stop. Each source decision can fund only one sleeve. External holdings and the other sleeve's positions cannot be sold. A lower available balance reduces opening capital. Later deposits cannot increase it automatically.

Live evidence accumulates only when a qualified investment leads to an order. The monitor retains the decision, broker order, actual fills and actual final fees. Source withdrawal, expiry and risk controls can cancel an unfilled order. Operational testing supplies no investment-performance history to the seven registered strategies.

## Proposed expansion of live capital

The December 3 proposal uses one Moomoo cash budget, a passive core and a tactical sleeve. It specifies evidence separately for passive exposure, execution reliability, tactical signals and unvalidated active selection. The earlier proposed universal expansion counts have been superseded. The signed original rules remain active. [Proposed mandate and decisions requiring owner approval](PROPOSED_MANDATE.md)

The research publisher checks the signed-in subscription allowance before generating a material review. A verified exhausted window defers the request to the provider reset. Unavailable allowance evidence schedules a later check. The live monitor requires completed source-matched research for each native purchase and requests cancellation of any affected outstanding purchase. Accounting, order reconciliation, marking and verified exits run independently of the model.

## Operating controls

From this Equity worktree, run the following command to activate the independent stop. It creates the owner-only STOP file even when the broker or scheduler is offline.

```sh
python3.13 -B -m experiments.pilot.service stop
```

The stop and private status live under `~/Library/Application Support/EquityLivePilot`. `readiness.md` reports orders, rationale, fills, costs, exposure and account status. `current.json` contains the full gate evidence. An outstanding `fault.json` records a failed callback and takes precedence over the last successful report. The same launchd job evaluates gates, performs reconciliation and controls execution. It never changes the owner's limits. Research continues through the existing scheduled services. The user may also revoke the pilot grant in Moomoo.

## Proposed future authorizations

Advanced instrument budgets and route-specific qualification evidence appear in the [proposed mandate](PROPOSED_MANDATE.md). Their current live allocation is zero.
