# Operational integration and deployment

**December 2, 2026.** The owner's read-only Moomoo connection is authenticated. A deterministic client runs discovery and named tools through the supported Codex App Server without starting a model turn. The first authenticated session returned one account, funds, positions, year-to-date orders, fills, fees and cash activity. The owner-private account report holds the financial values. [Connection verification](evidence/connection.json) · [Broker capability tests](broker/README.md) · [Account reconciliation](account/README.md)

| Workstream | Result | Limit or next action |
|---|---|---|
| Market data and advanced instruments | Live tests exercised share and option books, historical prices, expirations, chains, Greeks, IV, quoted verticals, symbol margin terms and account-specific size estimates. The matched simulator runs eight alternatives from the same funded inventory and traces decisions through execution and attribution. | Observed venue spreads and depth inform cost checks. Firm atomic spreads, consolidated executable pricing, a committed locate, recall terms, the owner's debit rate and applicable fractional rules require further evidence. Each missing field blocks verified classification. [Matched instruments](strategy/README.md) |
| Risk and policy | Each of the seven registered leverage/drawdown profiles ran in fixed and adaptive form. All 14 crossed their own drawdown thresholds in the historical evidence. Concentration, financing, hedge behavior, assignment and forced reduction are exercised independently. | The owner retains the choices of tolerable drawdown, leverage, sizing and real capital. The four engines and five accounts still follow the Phase VI registration. [Risk evidence](strategy/results/risk.json) |
| Quote-cost control | Before its first eligible session, commit `b907917b` registered a one-share QQQ comparison between the original assumed spread and a qualifying Nasdaq venue quote for a previously sealed decision. | Earliest regular-close observation is December 3 at 3:45 p.m. Eastern. A timely eligible decision, current source evidence and permission to retain the specified derived result are required. [Registration](strategy/quote_cost_registration.json) |
| Actual performance | The new account reconciliation checks each posted USD cash balance, trade principal and order fee against the broker. It joins independently reconstructed closing valuations across the two accounts. Cash-basis and gross dividend-accrual results are reported separately. | Unspecified cash posting time zones, single-account receipt clocks and the latest close's unconfirmed finality are marked in the private result. Further household statement coverage requires complete Chase activity and matching transfer records. [Measurement and outstanding records](account/README.md) |
| Operations | One additional research-only LaunchAgent publishes private daily, weekly, monthly and checkpoint reports, monitors authorization, and retains overlapping account history. It uses a local notification on a change in incident status. The original Nasdaq experiment, five portfolio books and recommendation registry keep their existing writers. | Logged-in, awake macOS is required for timely callbacks. Local job and notification receipts establish what ran. User observation of a notification and off-machine disaster recovery remain unverified. [Operating guide](operations/README.md) · [Host evidence](evidence/host.json) |

## Owner actions

The read-only grant is active. To extend household returns, supply complete Chase statement activity and dated holdings for the uncovered periods, with the two legs of any inter-account transfers. Broker evidence can be collected automatically where the existing grant permits it.

Before expanding advanced simulations, confirm the relevant derived-data retention rights and account-specific financing, borrowing, fractional and options terms. Live deployment and real risk limits remain separate future decisions. No trading, paid market-data subscription or account change was requested through the broker.

## Verification

Run the following from this branch. The first command verifies the new deterministic integrations and three regenerated artifacts. The second verifies the original six operating roles and the installed publisher. The original Phase VI replay and hardening verifier remain independently executable. [Tests and replay](evidence/verification.json) · [Acceptance criteria and remaining blockers](evidence/acceptance.json)

~~~sh
python3.13 -B -m experiments.operational_integration.verify
python3.13 -B -m experiments.operational_integration.host
python3.13 -B -m experiments.operational_integration.operations.deploy status
~~~
