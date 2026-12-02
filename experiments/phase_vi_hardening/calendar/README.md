# Exchange calendar and the 756-session endpoint

The NYSE holiday table lists 2026, 2027 and 2028. All published full and early closes across those years match the installed Phase VI cash-equity calendar. From the December 2, 2026 anchor there are **522 eligible sessions through December 29, 2028**. The remaining **234** sessions require an official later calendar. The primary endpoint remains session 756. The precise date is unknown. The frozen Nasdaq experiment reaches its separate 126-session endpoint in 2027. [Dated source comparison](../evidence/calendar.json) · [NYSE trading calendar](https://www.nyse.com/trade/hours-calendars) · [NYSE Group announcement](https://ir.theice.com/press/news-details/2025/NYSE-Group-Announces-2026-2027-and-2028-Holiday-and-Early-Closings-Calendar/default.aspx)

## Verify and prepare

Run from the hardening worktree. The public check uses the fixed NYSE HTTPS URL. The optional cache saves the precise public HTML addressed by its SHA-256. No research ledger is opened.

~~~sh
python3.13 -m experiments.phase_vi_hardening.calendar.calendar_review audit --retain "$HOME/Library/Application Support/EquityHardeningAudit/calendar"
python3.13 -m unittest experiments.phase_vi_hardening.calendar.test_calendar
~~~

Once the exchange publishes 2029, the following command can stage a candidate. With the source available on December 2, 2026 it exits with status 2 and produces no patch.

~~~sh
CALENDAR_REVIEW_DIR=$(mktemp -d)
python3.13 -m experiments.phase_vi_hardening.calendar.calendar_review prepare --year 2029 --out "$CALENDAR_REVIEW_DIR/calendar.patch"
git apply --check "$CALENDAR_REVIEW_DIR/calendar.patch"
~~~

The tool checks year and holiday coverage, actual weekday/date correspondence, non-observance notes, early-close times, separate option hours and agreement with the previously registered year. It proposes only the next contiguous year. The operator must check the candidate dates against a second official publication and any exceptional exchange or banking notices, then run the Phase VI calendar, simulator, collector, health, reporting and clean replay checks in an isolated release. A changed publication format or disagreement needs review. A banking-only or ad hoc closure can change settlement even when the exchange is open. [Staging implementation](calendar_review.py) · [Production of a known 2028 extension in tests](test_calendar.py)

Deploy a verified operational calendar release using the existing Phase VI stop/activate procedure with the original research state and registration. Compare every pre-extension date, all existing portfolio digests, and the ledger head before and after the release. Supply the extension before the final 2028 close because the collection, order and settlement paths can ask for the next session while valuing December 29. The previous decision registry has its own through-2028 outcome calendar and needs a corresponding, separately verified maintenance release if its own markouts extend into 2029. The historical Nasdaq release has its own completed-by-2027 scope. [Registered operating procedure](../../phase_vi/shadow/OPERATIONS.md) · [Prior decision outcome calendar](../../phase_v/registry/evaluate.py)


The installed settlement calculation has a separate Saturday Veterans Day observance discrepancy in 2028. Its earlier review deadline and the clearinghouse evidence needed for activation are detailed in the [settlement review](SETTLEMENT.md).
