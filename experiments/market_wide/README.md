# Market-wide stock research

The historical study starts at research commit `7365cfcf`. The original protocol is in commit `43351322`. The prospective registration and coefficients were sealed at `a35f1bba`. Subsequent research replays write their fitted coefficients into the research outputs. The registered pair of paper portfolios continues to use the original coefficients.

Run these commands from the root of this research checkout with Python 3.13, NumPy, pandas and requests. Historical verification reads the retained inputs in the sibling audit workspace. The six cash mergers have linked primary records in `corporate_actions.json`. The screen pins the upstream Git archive at `a252795b3c311ad7aeeb55acfaf85ac564b8cb76`. The input manifest covers raw supplemental quotes, filing vintages and the seed inputs. Earlier filing archives used by the original rules have their own source manifests.

```sh
python3 experiments/market_wide/reproduce.py verify
python3 experiments/market_wide/reproduce.py replay
python3 -m unittest -q experiments.market_wide.test_wide
python3 -m experiments.operational_integration.operations.deploy status
```

Replay builds a temporary research workspace and regenerates the historical listings, features, intraday candidates, holdings, inference and ledgers. The archived price source includes securities that subsequently disappeared. Some archived names lack executable bars. Missing entry inputs cause rejection. Verified terminal consideration supplies the valuation for covered cash acquisitions. Residual missing held marks receive an explicit loss stress. Retrospective figures are in US dollars. Real-time broker receipts are dated observations and must be retained separately.

Acquisition for a new research copy uses the original symbol archive and the free public endpoints. The retained vintage is needed for an exact replay because current endpoints can revise history or delete five-minute bars. The archive lives in `.research-data-private/market-wide-20261203/symbols.git`. Use `history.py` to construct dated shortlists, `prices.py` to retrieve available candidate candles, `python3 -m experiments.market_wide.catalysts` for the bounded filing sample, and `seed.py` for the dated trailing baseline. `current.py` captures the post-close screen through the existing authenticated, read-only market-data transport and preserves each successful dated capture.

The existing operational-report launch agent runs the prospective research on its regular cadence. It stores the decision, fill, exit, forecast, fee, market timestamp, and evidence hashes in the private market-wide SQLite journal. A same-day retry reuses the sealed slot. A later observation of bid or ask and displayed size is required for simulated execution. The diagnostic intraday observations use completed five-minute bars and the provider's explicit millisecond bar-end clock. Study data and schedules have no live order path. A new model or economic rule requires a new version and prospective start date.
