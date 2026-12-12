# Equity Research — AI operating decision

## Division of work

Codex is the recurring investment researcher. It reads primary evidence,
maintains company theses, tests valuation assumptions and countercases,
compares opportunities including the case for holding cash, and revisits
earlier judgments. The output can change a decision through **validated
research records**. Keep the date, source, decisive assumptions, contrary
evidence, uncertainty and next check with the original version.

Software validates the inputs, reconciles accounts and orders, computes
valuations, exposure and whole-share sizes, enforces policy and checks
publication and execution prerequisites. A research priority can change
without an eligible trade. A complete company model still needs a current
plan and the applicable account, strategy and entry checks. Main Equity
leaves the final decision and execution to the owner.

## Recurring assignments

These are four existing Codex app heartbeats on the same analyst thread.
Use the saved assignment and its installed validators for the actual run.
Times below are Eastern, subject to the applicable calendar and admission
rules. A configured start is distinct from a completed assignment.

| Assignment ID | Work and evidence | Write and delivery boundary |
|---|---|---|
| `automation` | Weekday 08:45 and 13:45 full reviews. Assess urgent held risks, then company cases, event risks, alternatives and conditional plans. | Validated research amendments and full no-send recomposition. Leave ordinary mail to the scheduled sender. |
| `market-hours-short-equity-assessments` | Exchange sessions at 09:30, 11:00, 12:30, 14:00 and 15:30 before actual close. Use the admitted claim, current held-risk observation and bounded continuation. | Ten-minute claim. Use approved writers and completion receipts. A public-only binding repair has its own path. No direct mail. |
| `extended-hours-equity-research` | Weekday checks at 06:35, 08:35, 16:20, 17:20 and 19:20 within verified session windows. Review material risk, issuer news, current plans and quote evidence. | Production research read-only. Keep private receipts. Only existing qualifying watch or tactical alerts via the authorized Gmail route. |
| `long-term-equity-entry-watch` | Weekday 16:40 close-based case review. Verify the dated thesis, event risk and both qualifying regular closes. | Production research read-only. Maintain private case and episode history. Only existing qualifying watch alerts via Gmail. |

Start each assignment with the installed [policy reader](../09_scripts/equity_research/assignment_policy.py)
and the exact ID. Retain `policy.version`, `config_sha256`, `revision` and
`receipt_path` even on a quiet run. Use the validated policy and cadence.
If validation fails, record the failure, withhold dependent conclusions
and publication, and continue independent read-only research. Recheck changed
inputs or release. A rollout probe is separate from an assignment start.
Temporary deployment observers have no analyst duties.

For accepted changes follow [analyst follow-through](analyst_followthrough.md)
and [assessment cadence](assessment_cadence.md). Inspect the actual generation
and both brief bodies after recomposition. Preserve partial work and the next
dependency. An unchanged completed case needs no repeated model investigation.
The installed sender verifies [main delivery](daily_delivery_policy.md). The
watches preserve their separate recipient, session, durable claim, duplicate
and uncertain-attempt protections. Read the exact Gmail ID back in Sent.
Never infer inbox arrival or trading activity from a message.

## Sign-in, usage and cost

Use the existing ChatGPT subscription for these Codex assignments. Do not
buy credits or switch to API-key billing. Verify the actual client's sign-in
with `codex login status` using its executable. Keep authentication outside
the repository. The [authentication guide](https://learn.chatgpt.com/docs/auth)
describes the two access paths. The [billing guide](https://help.openai.com/en/articles/9039756-managing-billing-for-chatgpt-and-the-api-platform)
explains separate OpenAI API billing.

- App heartbeats consume Codex usage. A schedule, a policy receipt and an
  accepted analyst amendment answer different questions. None measures the
  account's total token usage or dollar spend.
- Main `active_production_config.json` fields under `model_policy` govern
  embedded inference in the deterministic pipeline only. Calls stay disabled.
  Its zero counters and cap do not measure or prohibit Codex analyst work.
- The separate research publisher checks its pinned CLI, requires a ChatGPT
  session, checks allowance and submits grouped public evidence through an
  isolated `codex exec --json` review. Reported tokens concern that path alone.
  Its installed provider differs from the compatibility copy on main. Do not
  replace one with the other during maintenance.

## Separate Pilot authority

The [Moomoo cash Pilot](repository_layout.md#moomoo-services) can act
autonomously within its own authorization. Its deterministic service checks
required source-linked research for affected purchases, available funds,
broker state and execution conditions. Model text cannot submit an order or
override those checks. Monitoring and reconciliation operate independently of
a new model call. Advanced Trading, including the proposed assignment
projection, awaits separate qualification and activation. None of the four
current assignments operates a broker or grants that activation.
