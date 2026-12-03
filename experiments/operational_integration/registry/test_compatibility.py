"""Delivery-kind checks at the original recommendation reader's file boundary."""

from contextlib import contextmanager
import csv
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from .compatibility import prepare


def fingerprint(obj):
    encoded = json.dumps(obj, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return sha256(encoded.encode()).hexdigest()


@contextmanager
def reader(root):
    build = prepare(root)

    def load(name):
        spec = importlib.util.spec_from_file_location(name, build / (name + ".py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    with patch.dict(sys.modules, {"engine": load("engine")}):
        yield load("capture").read_source


class RegistryInput(unittest.TestCase):
    def test_confirmed_notice_is_excluded_and_unknown_or_malformed_decisions_still_fail(
        self,
    ):
        at = "2026-12-03T11:14:00-05:00"
        common = dict(
            cycle_date="2026-12-03",
            generated_at=at,
            headline="Market risk",
            automatic_action_allowed=False,
            trading_eligibility_granted=False,
            email_authorized=False,
        )
        delivery = dict(
            mode="risk_review_alert",
            slot_id="2026-12-03/11:00",
            purpose_key="risk-review:2026-12-03/11:00",
            meaning_key="risk_review_v1=" + "a" * 64,
        )
        notice = dict(
            common,
            schema_version="equity_risk_review_delivery_v1",
            risk_review_alert=dict(
                common, schema_version="equity_risk_review_alert_v2"
            ),
            risk_delivery=delivery,
        )
        notice["decision_fingerprint"] = fingerprint(notice)
        malformed = {**notice, "trading_eligibility_granted": True}
        malformed.pop("decision_fingerprint")
        malformed["decision_fingerprint"] = fingerprint(malformed)
        reason = ";".join(
            [
                "delivery_mode=risk_review_alert",
                "publication_status=risk_review",
                "delivery_purpose_v1=" + delivery["purpose_key"],
                delivery["meaning_key"],
            ]
        )
        status = dict(
            schema_version="equity_mandatory_status_brief_v1",
            cycle_date=common["cycle_date"],
            generated_at=at,
            scheduled_slot="morning",
            automatic_action_allowed=False,
            headline="Research status — no current trading instruction",
            failure_reason="unavailable",
            status="current_refresh_pending",
            status_summary="Awaiting research",
            boundaries=dict.fromkeys(
                (
                    "trade_placed",
                    "broker_connected",
                    "broker_account_read",
                    "order_code_created",
                ),
                False,
            ),
            observed_source={},
            refresh_observation={},
            assessment_delivery_policy={},
            verification_scope="source pending",
        )
        status["decision_fingerprint"] = fingerprint(
            {k: v for k, v in status.items() if k != "generated_at"}
        )
        slot_markers = "delivery_mode=scheduled_brief;scheduled_slot=morning;delivery_purpose_v1=brief:2026-12-03:morning"
        inputs = [
            ({"decision_code": "hold", "held_positions": ["SPY"]}, "normal"),
            (notice, reason),
            (status, slot_markers),
            (status, slot_markers + ";publication_status=status_only"),
            (status, slot_markers + ";publication_status=verified_decision"),
            ({**status, "decision_code": "buy"}, slot_markers),
            (malformed, reason),
            ({"schema_version": "daily"}, "normal"),
            (notice, "normal"),
            ({"decision_code": "hold", "held_positions": ["QQQ"]}, "normal"),
        ]
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "sent_decisions.local"
            archive.mkdir()
            with (root / "delivery.csv").open("w", newline="") as output:
                writer = csv.DictWriter(
                    output,
                    fieldnames=(
                        "timestamp",
                        "email_sent",
                        "cycle_date",
                        "reason",
                        "decision_fingerprint",
                        "decision_sha256",
                    ),
                )
                writer.writeheader()
                for payload, message in inputs:
                    raw = json.dumps(payload).encode()
                    digest = sha256(raw).hexdigest()
                    (archive / (digest + ".json")).write_bytes(raw)
                    writer.writerow(
                        dict(
                            timestamp=at,
                            email_sent="yes",
                            cycle_date="2026-12-03",
                            reason=message,
                            decision_fingerprint=payload.get(
                                "decision_fingerprint", ""
                            ),
                            decision_sha256=digest,
                        )
                    )
            with reader(root) as read:
                errors = []
                out = list(read("deliveries", root / "delivery.csv", at, errors))
            self.assertEqual([r[4] for r in out], [None, "SPY", None, "QQQ"])
            self.assertEqual(len(errors), 5)
