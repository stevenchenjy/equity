# Prospective evaluation of Equity decisions

A dedicated macOS user LaunchAgent polls the existing authorized local research stores every 15 minutes while the user is logged in. It records what Equity knew when a recommendation was captured and subsequently measures what happened to the security. All records, issuer-level receipts and outcomes are kept in the owner's private application-support directory. At inception, December 2, 2026 at 00:59 Eastern, the registry contained zero new decisions and zero completed checkpoints. Historical recommendations have their own census. [Dated operating receipt](../evidence/registry_status.json) · [Measurement protocol](protocol.json) · [Historical comparison](../history/README.md)

### What gets recorded

| Source | Meaning |
|---|---|
| Recommendation snapshot and canonical capital-decision generation | Preserve the source identity, version, economic wording and aware source timestamp. A known no-action outcome, a known blocker and an unobserved assumption carry distinct meaning. |
| Dated delivery receipt and content-matched publication | Bind the envelope to its archived bytes and record its opportunity roles. This records delivery evidence and preserves the original decision clock where available. A repeated publication can describe the same opportunity. |
| Research assessment and opportunity journal | Include first detections and state transitions regardless of later trading. Retain rejections, deferrals, insufficient evidence and negative assessments with their native meaning. Repeated observations of an unchanged opportunity do not create independent tests. |
| Optional private submissions and follow-ups | Capture a skipped idea, explicit no-action decision, probability forecast or scenario with information unavailable in the source adapters. A later independently sourced catalyst outcome or actual execution annotation links to the original sealed decision. |

Every normalized record retains the original input plus fields for thesis, evidence and source quality, supporting and negative evidence, missing evidence, return scenarios, downside, uncertainty, catalysts, holding horizon, invalidation, alternatives, portfolio correlation, capital, costs and instruments. A blank cost or missing probability stays unknown. Native bear/base/bull price levels retain their original units. Price scenarios alone do not define probabilities. Execution linkage and recommendation quality are separate. The broad market comparator is SPY. Source-specified sector comparators take precedence. The fallback uses all 503 equity holdings in the 11 public State Street sector baskets dated November 30, 2026, plus one legacy Dow name. The crosswalk is frozen at capture. Across 7,310 historical snapshots it would cover 4,549 records and 22 of 43 distinct tickers, compared with 1,380 and five under the earlier Dow map. These counts measure mapping coverage only. Unresolved sectors leave sector attribution unavailable. [Issuer source receipts](sector_sources.json) · [Frozen public baskets](sector_baskets.json)

### Timing and outcomes

The service uses its own receipt time as the binding forecast clock. A legacy source with an earlier timestamp cannot gain an earlier entry date by arriving late. It labels late records. Start at the first regular US session **strictly after the New York calendar date of sealing**, mark at that close, then evaluate 1, 5, 10, 20, 60 and 126 further sessions. For example, a December 2 capture starts at the December 3 close and reaches its first checkpoint at the December 4 close. Wait until 18:00 Eastern for the current date's price observations. Scheduled holidays are pinned through 2028; a missing price on a scheduled session requires investigation or recovery. [NYSE session calendar](https://www.nyse.com/trade/hours-calendars)

At the first eligible observation the registry seals the origin close and each available adjacent-session gross return with its source hash. A later provider revision cannot change a previously sealed daily return. New sessions compose these returns to measure security, SPY-relative and available sector-relative performance and favorable/adverse closing excursions including the zero origin. Intraday extrema, execution quality and private portfolio P&L require different observations. For an explicitly forecast probability of positive absolute return at the matching horizon, compute a Brier score. A dated nominal USD target can receive a signed terminal error under the recorded price-basis and split checks. Retrospective time-to-thesis claims require separately linked, dated outcome evidence. Statistically meaningful calibration needs enough unique decisions and independent formation dates in each group. Never pool deliveries, source snapshots and capital generations as independent bets.

### Operation and recovery

The service uses a private SQLite ledger with append-only triggers, a chained digest, atomic writes and a writer lock. Raw price responses are retained privately with digests. It can catch up after login; a late capture keeps its actual timestamp. These controls make accidental rewrites detectable. The owner controls the Mac, database and local clock. There is no independently administered external timestamp or off-host custody. Retention gaps in the upstream archives or a powered-off Mac can still cause missing decisions. Original and revised source content remain distinguishable.

From the research checkout, these commands inspect the installed service and verified data. The first command reads the installed release, scheduler state, last successful run, and verified ledger head. A manual collection runs the same research operation and retries pending sources or marks. A release installation uses its own label and content-addressed code directory. It can be repeated for a verified implementation change.

~~~sh
python3 experiments/phase_v/evidence/operations.py
python3 experiments/phase_v/registry/run.py verify
launchctl print "gui/$(id -u)/local.equity.research.decision-evaluation-v1"
python3 experiments/phase_v/registry/run.py collect
python3 experiments/phase_v/registry/install.py
~~~

The state directory is `~/Library/Application Support/EquityDecisionResearch`. Its `last_run.json` includes source-level details, ticker records and grouping counts. The legacy decisions total includes publication headers. A missing generation clock places a delivered opportunity in a publication-time-only cohort. A redelivery of a pre-inception decision contributes a receipt. `last_attempt.json` records failures even if no cycle completes. The service checks the previous successful head and the inception receipt before extending the chain, and requires restoration when the original database is lost. Keep `ledger.sqlite3` with its SQLite sidecars or use SQLite's backup API to take a consistent private backup. Preserve `quotes/`, `inbox/`, the installed release and the dated receipt. Verify against a previously retained trusted head before accepting a restored copy. Source and price failures leave gaps pending. Unsupported instruments/currencies and absent historical bars can prevent evaluation. The separate frozen Nasdaq service retains its own registration, simulating rules and recovery process. [Nasdaq operating guide](../../phase_iv/forward/README.md)

### Private structured record

The following **fictional schema example** is deliberately undated. Substitute a genuinely current, offset-aware source time when recording an actual decision. Save one complete JSON object per file through an atomic rename into the private `inbox/`. Never copy a sample record into the active ledger. Source-sealed blank fields remain blank even if a later analyst can fill them in.

~~~json
{
  "decision_id": "unique-opportunity-version",
  "source_time": "<actual ISO 8601 timestamp with timezone>",
  "ticker": "SPY",
  "disposition": "deferred",
  "thesis": "Written economic prediction and reason for deferral",
  "sources": ["Private reference to dated primary evidence"],
  "source_quality": "Primary source with a material coverage gap",
  "negative_evidence": ["Observed counterevidence"],
  "missing_evidence": ["Unobserved input"],
  "holding_period": "20 US sessions",
  "alternatives": ["cash"],
  "forecast": {"sessions": 20, "probability_positive": 0.55}
}
~~~

For later evidence, use a separate object with `kind=follow_up`, the sealed ledger `decision_id`, an aware `observed_at`, `source_reference` and `outcome` of realized, missed, unknown, invalidated, executed, deferred or declined. The latter records an annotation with evidence. Broker quantity, price, fees and cash flows belong to the independently reconciled account ledger. [Working capture adapters](capture.py) · [Evaluation](evaluate.py) · [Synthetic end-to-end tests](test_registry.py) · [Independent recovery and revision tests](test_audit.py)

