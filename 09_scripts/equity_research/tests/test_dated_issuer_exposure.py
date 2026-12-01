import hashlib
import json
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from _support import SCRIPT_DIR  # noqa: F401
from dated_issuer_exposure import issuer_exposure, render_exposure


class DatedIssuerExposureTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.now = datetime.fromisoformat("2026-11-30T12:00:00-05:00")
        self.at = "2026-11-23T16:10:00-05:00"
        self.issuer_at = "2026-11-13T13:46:59-05:00"
        self.positions = {"NVDA": "120", "SPY": "300", "OTHER": "80"}
        prefix = "05_risk_and_positions/"
        account = self.write(prefix + "current_account_state.local.json", {"cash_available":100,"account_total_value":600})
        positions = self.write(prefix + "current_positions.local.csv", "recorded positions")
        confirmed = self.write("06_execution_records/confirmed_execution_report.csv", "confirmed")
        self.broker = {"account":"Fixture account", "currency":"USD", "source":{"positions_and_balances_reported_asof_et":self.at},
                       "balances_usd":{"account_value":"600","cash_and_sweep_funds":"100","positions_market_value_excluding_cash_and_sweep":"500"},
                       "positions":[{"ticker":ticker,"market_value_usd":value} for ticker,value in self.positions.items()]}
        self.prefix = "06_execution_records/dashboard_feedback.local/"
        raw = self.encode({"accounts":{"chase":self.broker}})
        original = self.write(self.prefix + "chase_statement_sources/" + self.sha(raw) + ".json", raw)
        owner = self.write(self.prefix + "observations/fixture.json", {"observed_at":self.at, "feedback":{
            "inventory_complete":True,"account_observed":True,"chase_observation_sha256":original["sha256"]}})
        self.manual = {"schema_version":"phase5r_owner_snapshot_v1","owner_snapshot":True,"source_note":"Reviewed statement",
                       "account_sha256_after":account["sha256"], "positions_sha256_after":positions["sha256"],
                       "confirmed_execution_sha256":confirmed["sha256"],"observed_at":self.at,"recorded_at":self.at,"source":owner,
                       "chase_statement":{"account":"Fixture account","account_as_of":self.at, "account_value":"600",
                                          "observation":original,"current_position_values":self.positions}}
        self.write(self.prefix + "chase_statements.json", {"schema":"chase_activity_windows_v1","windows":[self.manual["chase_statement"]]})
        self.manual_path = prefix + "manual_account_snapshot.local.json"
        self.write(self.manual_path,self.manual)
        self.folder = "08_reviews/analyst_followthrough.local/20261113-1345/SPY/"
        self.html = ('<meta name="ISIN" content="US78462F1030"/><h3>Fund Top Holdings <span class="date">as of Nov 12 2026</span></h3>'
                     '<div><table><tr><td data-label="Name:">NVIDIA CORP</td><td data-label="Weight:">6.14%</td></tr>'
                     '<tr><td data-label="Name:">BROADCOM INC</td><td data-label="Weight:">2.65%</td></tr></table></div>')
        self.review_path = self.folder + "dated-core-and-common-exposure.local.json"
        self.seed_fund(self.html)

    def encode(self, obj):
        return json.dumps(obj).encode()

    def sha(self, raw):
        return hashlib.sha256(raw).hexdigest()

    def write(self, path, obj):
        raw = obj if isinstance(obj,bytes) else obj.encode() if isinstance(obj,str) else self.encode(obj)
        target = self.root/path
        target.parent.mkdir(parents=True,exist_ok=True)
        target.write_bytes(raw)
        return {"path":path, "sha256":self.sha(raw)}

    def seed_fund(self, html):
        self.source = self.write(self.folder + "state-street-holdings.original.html", html)
        self.source.update(available_at=self.issuer_at,source_url="https://www.ssga.com/us/en/intermediary/etfs/state-street-spdr-sp-500-etf-trust-spy")
        self.review = {"session":"2026-11-12","observed_at":self.issuer_at,"sources":[self.source],
                       "state_street_fund_weights_pct":{"NVDA":6.14,"AVGO":2.65,"information_technology":36.15}}
        self.write(self.review_path,self.review)

    def report(self):
        return issuer_exposure(self.root,self.now)

    def test_covered_issuer_dollars_nav_sensitivity_and_missing_components(self):
        data = self.report()
        self.assertEqual(data["status"],"dated_partial_coverage")
        self.assertEqual(data["fund_holdings_date"], "2026-11-12")
        self.assertEqual(data["account_as_of"],self.at)
        self.assertEqual(data["fund_to_account_days"],11)
        self.assertEqual(data["source_sha256"]["issuer_original"],self.source["sha256"])
        rows={r["issuer"]:r for r in data["issuers"]}
        self.assertEqual((rows["NVDA"]["direct_usd"],rows["NVDA"]["via_spy_usd"],rows["NVDA"]["covered_usd"]),(120,18.42,138.42))
        self.assertEqual(rows["NVDA"]["covered_pct_of_account_nav"],23.07)
        self.assertEqual(rows["NVDA"]["covered_loss_usd_per_1pct_issuer_decline"],1.38)
        self.assertIsNone(rows["OTHER"]["via_spy_usd"])
        self.assertEqual(rows["OTHER"]["covered_usd"],80)
        self.assertEqual(rows["AVGO"]["direct_usd"],0)
        self.assertIsNone(data["all_accounts_exposure_usd"])
        rendered="\n".join(render_exposure(data))
        for evidence in ["Chase","2026-11-12","2026-11-23","138.42","1.38","unknown"]:
            self.assertIn(evidence,rendered)

    def test_tampered_source_or_incorrect_issuer_date_never_quantifies_fund_slice(self):
        for html in [self.html.replace("6.14%","60.14%"), self.html.replace("Nov 12","Nov 14"),
                     self.html.replace("Fund Top Holdings","Index Top Holdings"), self.html.replace("US78462F1030","OTHER")]:
            with self.subTest(html=html):
                self.seed_fund(html)
                self.assertEqual(self.report()["status"],"fund_evidence_unverified")
        self.seed_fund(self.html)
        self.write(self.source["path"], self.html+"changed")
        self.assertEqual(self.report()["status"],"fund_evidence_unverified")

    def test_future_evidence_and_broken_account_bindings_are_explicit(self):
        self.issuer_at="2026-11-25T12:00:00-05:00"
        self.seed_fund(self.html)
        self.assertEqual(self.report()["status"],"fund_evidence_unavailable_at_account_date")
        self.manual["chase_statement"]["current_position_values"]={"SPY":"500"}
        self.write(self.manual_path,self.manual)
        self.assertEqual(self.report()["status"],"account_evidence_unverified")
        self.write(self.manual_path,{})
        self.assertFalse(self.report().get("issuers"))

    def test_reconciliation_fails_and_later_fills_keep_only_dated_measurement(self):
        self.manual["chase_statement"]["account_value"]="700"
        self.write(self.manual_path,self.manual)
        self.assertEqual(self.report()["status"],"account_evidence_unverified")
        self.manual["chase_statement"]["account_value"]="600"
        self.write(self.manual_path,self.manual)
        self.write("06_execution_records/confirmed_execution_report.csv","changed")
        result=self.report()
        self.assertEqual(result["status"],"dated_partial_coverage")
        self.assertFalse(result["current_account_files_match_observation"])

    def test_second_account_is_excluded_from_scoped_totals(self):
        # The same broker evidence envelope can contain a second account.
        raw = self.encode({"accounts": {"chase": self.broker, "other": self.broker}})
        ref = self.write(self.prefix + "chase_statement_sources/" + self.sha(raw) + ".json", raw)
        owner = self.write(self.prefix + "observations/fixture.json", {"observed_at": self.at, "feedback": {
            "inventory_complete": True, "account_observed": True, "chase_observation_sha256": ref["sha256"]}})
        self.manual["source"] = owner
        self.manual["chase_statement"]["observation"] = ref
        self.write(self.manual_path, self.manual)
        self.write(self.prefix + "chase_statements.json", {"schema": "chase_activity_windows_v1",
                                                          "windows": [self.manual["chase_statement"]]})
        report = self.report()
        row = next(r for r in report["issuers"] if r["issuer"] == "NVDA")
        self.assertEqual(row["covered_usd"], 138.42)
        self.assertIsNone(report["all_accounts_exposure_usd"])

    def test_undated_and_duplicate_weights_do_not_replace_missing_disclosure(self):
        for html in [self.html.replace("as of Nov 12 2026", ""),
                     self.html.replace("</table>", '<tr><td data-label="Name:">NVIDIA CORP</td>'
                                       '<td data-label="Weight:">6.14%</td></tr></table>')]:
            with self.subTest(html=html):
                self.seed_fund(html)
                self.assertEqual(self.report()["status"], "fund_evidence_unverified")
