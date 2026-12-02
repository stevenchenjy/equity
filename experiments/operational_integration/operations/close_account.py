"""Refresh the dated private actual-account report from complete broker history after 18:00 ET."""

from datetime import UTC, date, datetime, time, timedelta
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

from experiments.phase_vi.execution.calendar_clock import NY, session
from experiments.phase_vi_hardening.reporting import custody
from .account_cadence import BROKER

FIRST = date(2026, 12, 2)
HISTORY = ("account_orders_history", "account_fills_history", "account_cash_logs")
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def raw(obj):
    return (
        json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"
    ).encode()


def private_json(path):
    data = custody.read(path, private=True, missing=True)
    return json.loads(data) if data is not None else None


def micros(instant):
    return (instant.astimezone(UTC) - EPOCH) // timedelta(microseconds=1)


def sections(account, category, lower, upper):
    parts = account["history"][category]
    cursor = lower
    for page in parts:
        if (
            page.get("complete") is not True
            or not isinstance(page.get("rows"), list)
            or page["start_us"] != cursor
            or page["end_us"] < cursor
        ):
            raise ValueError("incomplete or overlapping account-history sections")
        cursor = page["end_us"] + 1
    if not parts or cursor != upper + 1:
        raise ValueError("account history misses declared coverage")
    return parts


def checked(data):
    if (
        data.get("schema_version") != 1
        or data.get("source") != "authenticated_mcp"
        or data.get("history_market") != "US"
        or data.get("complete_history") is not True
    ):
        raise ValueError("authenticated complete US history required")
    start = date.fromisoformat(data["range_start_et"])
    end = date.fromisoformat(data["range_end_et"])
    recorded = datetime.fromisoformat(data["recorded_at"])
    if recorded.utcoffset() is None or end > recorded.astimezone(NY).date():
        raise ValueError("account receipt date mismatch")
    lower = micros(datetime.combine(start, time.min, NY))
    upper = min(
        micros(recorded),
        micros(datetime.combine(end + timedelta(days=1), time.min, NY)) - 1,
    )
    result = {}
    for acct in data["accounts"]:
        key = acct["account"]["acc_id"]
        if key in result or not key:
            raise ValueError("ambiguous account")
        for cat in HISTORY:
            sections(acct, cat, lower, upper)
        result[key] = acct
    if not result:
        raise ValueError("empty account universe")
    return result


def tail_start(data):
    members = checked(data)
    boundary = {
        acct["history"][cat][-1]["start_us"]
        for acct in members.values()
        for cat in HISTORY
    }
    if len(boundary) != 1:
        raise ValueError("history tail pages disagree across categories")
    return (EPOCH + timedelta(microseconds=boundary.pop())).astimezone(NY).date()


def merge(before, after, previous_digest, recent_digest):
    old, fresh = checked(before), checked(after)
    if old.keys() != fresh.keys() or date.fromisoformat(
        after["range_start_et"]
    ) != tail_start(before):
        raise ValueError("incompatible history or account universe")
    boundary = micros(datetime.combine(tail_start(before), time.min, NY))
    merged = {
        **after,
        "range_start_et": before["range_start_et"],
        "accounts": [],
        "history_assembly": {
            "method": "replace entire overlapping complete broker sections",
            "previous_full_sha256": previous_digest,
            "refreshed_tail_sha256": recent_digest,
        },
    }
    for key, recent in fresh.items():
        prior = old[key]
        history = {
            cat: [p for p in prior["history"][cat] if p["end_us"] < boundary]
            + recent["history"][cat]
            for cat in HISTORY
        }
        needed = {
            r["order_id"]
            for p in history["account_fills_history"]
            for r in p["rows"]
            if r.get("order_id")
        }
        fees = {**prior["order_fees"], **recent["order_fees"]}
        fees = {oid: fees[oid] for oid in needed if oid in fees}
        complete = needed == fees.keys() and all(
            "rows" in item and "status" not in item for item in fees.values()
        )
        merged["accounts"].append(
            {
                **recent,
                "history": history,
                "order_fees": fees,
                "fee_coverage": {
                    "requested": len(fees),
                    "distinct_filled_orders": len(needed),
                    "complete": complete,
                },
            }
        )
    checked(merged)
    return merged


def stage_read(root, folder, lower, day, call):
    dest = custody.private_directory(root, folder, create=True)
    path = dest / "accounts.json"
    book = private_json(path)
    if book is None:
        if (
            call(
                [
                    "accounts",
                    "--private-dir",
                    str(dest),
                    "--start",
                    str(lower),
                    "--as-of",
                    str(day),
                ]
            )
            != "completed"
        ):
            raise ValueError("private broker history read unavailable")
        book = private_json(path)
    if (
        not book
        or book["range_start_et"] != str(lower)
        or book["range_end_et"] != str(day)
    ):
        raise ValueError("requested account window missing")
    checked(book)
    for account in book["accounts"]:
        for category in ("funds", "positions"):
            receipt = datetime.fromisoformat(
                account[category]["received_at"]
            ).astimezone(NY)
            if receipt.date() != day or receipt.time() < time(18):
                raise ValueError("post-cutoff account state missing")
    return path, book


def reconcile_marks(folder, _started_at):
    root = Path(__file__).resolve().parents[3]
    bootstrap = "import runpy,sys;sys.path.insert(0,sys.argv.pop(1));runpy.run_module('experiments.operational_integration.broker.marks',run_name='__main__')"
    proc = subprocess.run(
        [
            sys.executable,
            "-I",
            "-B",
            "-c",
            bootstrap,
            str(root),
            "--private-dir",
            str(folder),
            "--accounts-file",
            str(folder / "accounts.json"),
            "--as-of",
            datetime.now(UTC).isoformat(),
        ],
        cwd=root,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=240,
    )
    if proc.returncode:
        raise ValueError("private derived marks unavailable")


def account_report(folder, dest, session_key):
    from experiments.operational_integration.account.reconcile import reconcile

    return reconcile(private=dest, broker_dir=folder, report_key=session_key)[0]


def evidence(root, finished):
    # Use root-relative fixed layout and check both path custody and immutable fingerprints.
    target = Path(finished["account_path"])
    expected = root / "scheduled/nav" / finished["session"] / "attempts"
    if (
        target.parent.parent != expected
        or target.name != "accounts.json"
        or not target.parent.name.isdecimal()
    ):
        raise ValueError("unexpected scheduled account receipt")
    custody.private_directory(root, target.parent)
    for k, path in [
        ("account_sha256", target),
        ("marks_sha256", target.with_name("account-marks.json")),
    ]:
        if sha256(custody.read(path, private=True)).hexdigest() != finished[k]:
            raise ValueError("scheduled account or marks fingerprint changed")
    report = Path(finished["report_path"])
    if report.name != "REPORT.md" or not report.is_relative_to(
        root / "scheduled/nav" / finished["session"] / "reports"
    ):
        raise ValueError("unexpected private report receipt")
    custody.private_directory(root, report.parent)
    if (
        sha256(custody.read(report, private=True)).hexdigest()
        != finished["report_sha256"]
    ):
        raise ValueError("scheduled account report fingerprint changed")
    return target


def refresh(
    now, poll, call, *, root=BROKER, marks=reconcile_marks, report=account_report
):
    local = now.astimezone(NY)
    day = local.date()
    nav = custody.private_directory(root, root / "scheduled/nav", create=True)
    cutoff = datetime.combine(day, time(18), NY)
    older = [
        d
        for d in nav.iterdir()
        if d.is_dir() and d.name < str(day) and (d / "completed.json").is_file()
    ]
    latest = max((d.name for d in older), default=None)
    due = day - timedelta(days=1)
    while not session(due):
        due -= timedelta(days=1)
    result = {
        "latest_previous_scheduled_report": latest,
        "previous_session_missing": due >= FIRST and latest != str(due),
        "report_session": str(day),
        "cutoff": cutoff.isoformat(),
    }
    if day < FIRST or not session(day) or local < cutoff:
        return {**result, "status": "pending_close" if session(day) else "no_session"}
    home = custody.private_directory(root, nav / str(day), create=True)
    seal = home / "completed.json"
    finished = private_json(seal)
    if finished:
        evidence(root, finished)
        return {
            **result,
            "status": "completed",
            "private_report": finished["report_path"],
        }
    if poll.get("account_sync") != "completed":
        return {**result, "status": "broker_account_sync_unavailable"}
    attempts = custody.private_directory(root, home / "attempts", create=True)
    this_hour = attempts / local.strftime("%H")
    # A crash after staging source/marks reuses that exact attempt even across an hour.
    recoverable = sorted(
        (
            p
            for p in attempts.iterdir()
            if p.name.isdecimal()
            and p.name <= this_hour.name
            and not p.is_symlink()
            and p.is_dir()
            and not (p / "failure.json").exists()
            and (p / "accounts.json").is_file()
        ),
        reverse=True,
    )
    attempt = custody.private_directory(
        root, recoverable[0] if recoverable else this_hour, create=True
    )
    failed = private_json(attempt / "failure.json")
    if failed:
        return {**result, **failed}
    try:
        src = attempt / "accounts.json"
        if not custody.regular(src, private=True, missing=True):
            if latest:
                previous = evidence(root, private_json(nav / latest / "completed.json"))
            else:
                anchors = sorted((root / "scheduled/anchors").glob("*/*.json"))
                if not anchors:
                    raise ValueError("complete opening anchor unavailable")
                previous = anchors[0]
                custody.private_directory(root, previous.parent)
                original = custody.read(previous, private=True)
                if previous.stem != sha256(original).hexdigest():
                    raise ValueError("opening anchor fingerprint mismatch")
            book = private_json(previous)
            if latest:
                prior_raw = custody.read(previous, private=True)
            else:
                prior_raw = original
            start = date.fromisoformat(book["range_start_et"])
            anchor_sha = book.get(
                "full_history_anchor_sha256", sha256(prior_raw).hexdigest()
            )
            anchor = (
                root / "scheduled/anchors" / str(start.year) / (anchor_sha + ".json")
            )
            custody.private_directory(root, anchor.parent)
            if sha256(custody.read(anchor, private=True)).hexdigest() != anchor_sha:
                raise ValueError("retained full-history anchor mismatch")
            try:
                boundary = tail_start(book)
            except ValueError:
                boundary = None
            if boundary is not None:
                recent_path, new = stage_read(
                    root, attempt / "overlap", boundary, day, call
                )
            try:
                if boundary is None:
                    raise ValueError("requires new full window")
                full = merge(
                    book,
                    new,
                    sha256(prior_raw).hexdigest(),
                    sha256(custody.read(recent_path, private=True)).hexdigest(),
                )
            except (ValueError, KeyError, TypeError):
                # A different account set or changed page grid needs a fresh full read.
                full_path, full = stage_read(root, attempt / "full", start, day, call)
                full["history_assembly"] = {
                    "method": "fresh complete broker history",
                    "refreshed_full_sha256": sha256(
                        custody.read(full_path, private=True)
                    ).hexdigest(),
                }
            full["full_history_start_et"] = str(start)
            full["full_history_anchor_sha256"] = anchor_sha
            custody.publish(src, raw(full), private=True)
        marks(attempt, now)
        market = private_json(attempt / "account-marks.json")
        account_hash = sha256(custody.read(src, private=True)).hexdigest()
        if (
            market["accounts_sha256"] != account_hash
            or market["covered_market_date"] != str(day)
            or not market["accounts"]
            or any(not row["complete_position_values"] for row in market["accounts"])
        ):
            raise ValueError(
                "derived position marks lack session, completeness or account binding"
            )
        reports = custody.private_directory(root, home / "reports", create=True)
        output = report(attempt, reports, str(day))
        path = output / "REPORT.md"
        finished = dict(
            session=str(day),
            account_path=str(src),
            account_sha256=account_hash,
            marks_sha256=sha256(
                custody.read(attempt / "account-marks.json", private=True)
            ).hexdigest(),
            report_path=str(path),
            report_sha256=sha256(custody.read(path, private=True)).hexdigest(),
        )
        evidence(root, finished)
        custody.publish(seal, raw(finished), private=True)
        return {**result, "status": "completed", "private_report": str(path)}
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        subprocess.TimeoutExpired,
    ) as error:
        issue = dict(
            status="account_report_unavailable", error_class=type(error).__name__
        )
        custody.publish(attempt / "failure.json", raw(issue), private=True)
        return {**result, **issue}
