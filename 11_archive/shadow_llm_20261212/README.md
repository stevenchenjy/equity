# SHADOW_LLM evaluation retirement · December 12, 2026

Historical evidence only. The event-driven analyst, critic and judge experiment
has no active decision, delivery or execution consumer. Its old configuration,
scripts and evaluation rules provide no current authorization.

## Scope and recovery

The [recovery manifest](recovery_manifest.csv) records 14 retired paths,
the pre-split configuration, the earlier status reader and the shared CLI
provider at Git commit `ab45fe749e203e4cfb7af9f6f231ecc1d46f8482`.
It includes original paths, modes, Git blobs, byte lengths and SHA-256 hashes.
For forensic reading, use Git from a checkout containing that commit. Verify
the digest against the manifest before relying on the bytes.

```sh
git show ab45fe749e203e4cfb7af9f6f231ecc1d46f8482:00_project_control/shadow_llm_config.json | shasum -a 256
```

The full revision preserves the matching test fixtures, evaluator contract,
launchd template, installer, checker and wrapper. Never run its commands as
current instructions. The older production-model pilot has a [separate
archive](../phase5r_retired_20260831/README.md).

## Evidence checked on the local host

- Neither launchd label ending in `.shadoweval` was loaded. The
  `com.steven.equity_research.shadoweval` label was explicitly disabled.
  The older `com.steven.phase5r.shadoweval` retained an enabled override
  with its plist under `~/Library/LaunchAgents/EquityResearchRetired/`.
  Neither had a top-level installed plist. No matching Codex automation,
  cron entry or main daily launcher trigger was found.
- The runtime evaluation JSON was dated November 16, 09:08:52 ET. It recorded
  `blocked_invalid_archived_evidence`, zero valid bundles and six invalid
  archives. The old status writer still displayed that stale health row on
  December 12. The main source now omits that historical read. The separate
  workflow evaluation and momentum observations remain in the status report.
- Private evidence stays in place under the production checkout. The audit
  found 21 files in `08_reviews/shadow_llm/runs.local/`, eight in
  `packets.local/` and 428 in `reviews.local/`. The retained
  `00_project_control/run_logs/shadow_llm_calls.local.jsonl` ended September 5
  at 00:08:54 ET with 27 starts, 24 completions and three failures. These
  counts describe the observed records only. They establish neither current
  Codex usage nor billing. The original validation failures remain intact.

## Shared dependencies retained

The installed research publisher and Moomoo Pilot releases contain a separate
material-change review consumer. At `0870c47f`,
`experiments/investment_intelligence/resolution/reviews.py` imports
`shadow_llm_provider.py` and reads the pinned executable, digest, analyst model
and reasoning effort from `00_project_control/shadow_llm_config.json`.
`experiments/operational_integration/operations/deploy.py` packages both.
Their paths and those four values remain available. Main's compatibility
settings drop the evaluation allowance, routing, other roles and scheduler
permission. The installed provider version separately supports forced ChatGPT
login. This source retirement leaves those installed packages unchanged.

The remaining references in the scheduled research trees are compatibility
keys, release dependencies, historical renderers, comments or dated records.
No active OpenAI SDK or direct OpenAI API request was found in this path.
The separate [integration recovery table](/Users/messssi/Documents/equity/earnings-alpha-research/11_archive/shadow_llm_20261212/recovery_manifest.csv)
covers that branch's scheduler, tests, scripts, provider, configuration and
status reader. Of 13 registered
source worktrees, main and integration have no dedicated scripts left.
Eleven older or parallel branches, including the Advanced review, retain
their inherited copies. The separate production clone also retains its
prior files. Neither installed Moomoo service includes the evaluator.

The deterministic evidence packet and its legacy schema, credential filtering,
historical email rendering and frozen display keys remain intact. Portfolio
replacement comparisons, Nasdaq shadow research and other independent paper
experiments are outside this retirement.
