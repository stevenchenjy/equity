# Equity research maintenance and recovery

The maintained research integration is `integration/equity-20261203`, checked out at `/Users/messssi/Documents/equity/earnings-alpha-research`. It inherits the verified research lineage from `03cf5cbf` and keeps its historical registrations. The authoring `main` checkout is `/Users/messssi/Desktop/equity`. Production `main` and its evidence are at `/Users/messssi/LocalRuntime/equity`. Research integration and promotion are separate operations. The checkout hosting an integration branch is a source location. launchd executes committed release files or the production checkout as shown below.

| Subsystem | Installed authority | Essential state |
|---|---|---|
| Market-wide scanner, event-aware and earnings paper accounts, scheduled reports, read-only Moomoo observation, reconciliation | `EquityOperationalReports/releases/<digest>`, immutable manifest | `EquityOperationalReports` databases, reports and market receipts |
| Moomoo live pilot and its risk monitor | `EquityLivePilot/releases/<digest>`, independent service | Private pilot ledger and local authorization state |
| Native decisions and published evidence | Production checkout, plus `EquityDecisionResearch/releases/<digest>` for the prospective decision registry | Production evidence, publication receipts, decision journal |
| Five Phase VI shadow portfolios | `EquityMultiHorizonResearch/releases/<digest>` | Separate collector and health schedules and the five simulation ledgers |
| Frozen Nasdaq forward test | `EquityNasdaqShadow/releases/<digest>` | Original registration and ledger. The user cron entry separately runs the `EquityNasdaqShadowWitness` release |
| Local account evidence | `EquityAccountResearch/releases/<digest>` | Local account-evidence captures and reconciliation inputs |
| Production refresh, decision, wake lock, storage mount and swing observations | Production checkout and `EquityResearch/bin` | Existing production data, scheduling receipts and logs |

Names starting with `Equity` in the table are under `~/Library/Application Support`. The user LaunchAgents launch their services on the registered schedules. Consult the actual plist and release manifest for the pinned revision. Preserve the collector and its independent witness or health job as distinct services. The older disabled Shadow LLM plist has a local recovery copy. The tracked evaluation template remains available for explicitly authorized evaluation.

## Where work belongs

- New maintenance belongs on the integration branch. Review separately before updating either production or the installable research publisher.
- Frozen specifications and archived research results remain versioned. Preserve their original input vintages and receipt hashes. Use a new register entry for a new research configuration.
- Keep private broker/account evidence, local SQLite files, account settings, OAuth material and generated runtime reports outside versioned source.
- Git already contains reproducible historical research artifacts and the maintained Graphify navigation files. Keep raw replay caches, vendor ZIPs, and background logs in their existing private storage. Review retention rules before compressing or deduplicating published evidence.
- The integrated workflow evaluation includes the dated issuer-risk diagnostics from `225cb33b`. The objective-evidence writer uses verified macOS filesystem compression for new view-history JSON receipts of at least 1 MiB. It preserves their paths and readable bytes and can publish ordinary bytes when compression is unavailable. The production strategy registry still binds its original shared decision and assessment writers.

## Local recovery

The owner-only audit directory is `/Users/messssi/Documents/equity/consolidation-20261203.local`. It contains the original ref and checkout map, detached and reflog objects, verified Git bundles, archived plists, exact worktree overlays and checksums for the backed-up research data. Keep the bundles private. The source and runtime archive references live below `refs/archive/equity/20261203/`, outside the normal branch namespace.

Recreate a removed checkout by locating the original ref in the audit index, then running the following from the authoring repository with the appropriate ref and an empty destination.

```sh
git worktree add --detach <restore-path> <archived-ref>
```

Apply the archived overlay to the recovered checkout after verifying its SHA-256. Apply the staged binary patch to the index first, then apply the unstaged patch to the working tree. Restore a bundle into a fresh bare repository with `git fetch <bundle-path> '+refs/*:refs/*'` so non-branch recovery refs are included. Verify object integrity before reconnecting any installed service. Restore database snapshots to a staging directory and compare ledger identity before choosing an operational recovery point.
