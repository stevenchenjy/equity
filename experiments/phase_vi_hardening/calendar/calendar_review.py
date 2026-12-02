"""Validate the official NYSE cash-equity calendar and stage an append-only year extension."""

import argparse
from datetime import date, datetime, timedelta, timezone
from difflib import unified_diff
import hashlib
import json
from pathlib import Path
import re
import subprocess

from bs4 import BeautifulSoup
from experiments.phase_vi.execution import calendar_clock as frozen
from experiments.phase_vi.shadow.common import ANCHOR, POLICY

URL = "https://www.nyse.com/trade/hours-calendars"
SOURCE = Path(frozen.__file__)
REL = "experiments/phase_vi/execution/calendar_clock.py"
WEEKDAY = r"(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)"
MONTH = r"(?:January|February|March|April|May|June|July|August|September|October|November|December)"
SHORT = rf"{WEEKDAY}, {MONTH} [0-9]{{1,2}}"
FULL = SHORT + r", [0-9]{4}"
EXPECTED = {
    "New Year's Day",
    "Martin Luther King, Jr. Day",
    "Washington's Birthday",
    "Good Friday",
    "Memorial Day",
    "Juneteenth National Independence Day",
    "Independence Day",
    "Labor Day",
    "Thanksgiving Day",
    "Christmas Day",
}


def actual_date(text):
    dt = datetime.strptime(text, "%A, %B %d, %Y").date()
    if dt.strftime("%A") != text.split(",")[0]:
        raise ValueError("weekday/date mismatch")
    return dt


def published(raw):
    soup = BeautifulSoup(raw, "html.parser")
    tables = [
        t
        for t in soup.find_all("table")
        if "Good Friday" in t.get_text(" ", strip=True)
    ]
    if len(tables) != 1:
        raise ValueError("unrecognized or ambiguous official holiday table")
    records = [
        [
            c.get_text(" ", strip=True).replace("’", "'")
            for c in r.find_all(["td", "th"], recursive=False)
        ]
        for r in tables[0].find_all("tr")
    ]
    header = records[0]
    if header[0] != "Holiday" or any(
        not re.fullmatch(r"20\d{2}", col) for col in header[1:]
    ):
        raise ValueError("unexpected year header")
    years = [int(y) for y in header[1:]]
    if len(set(years)) != len(years) or len(years) < 2:
        raise ValueError("incomplete year coverage")
    notes = {}
    section = next(
        (
            n
            for n in tables[0].parents
            if any(
                "Each market will close early" in p.get_text(" ", strip=True)
                for p in n.find_all("p")
            )
        ),
        None,
    )
    if section is None:
        raise ValueError("missing official early-close notes")
    for p in section.find_all("p"):
        t = " ".join(p.stripped_strings).replace("’", "'")
        m = re.match(r"^(\*+)\s*(.*)$", t)
        if "will close early" in t and not m:
            raise ValueError("unlabelled early-close note")
        if m and m[1] in notes and notes[m[1]] != m[2]:
            raise ValueError("conflicting footnotes")
        if m:
            notes[m[1]] = m[2]
    early_notes = {}
    for label, paragraph in notes.items():
        if "close early" in paragraph:
            prefix = "Each market will close early at 1:00 p.m. (1:15 p.m. for eligible options) on "
            if not paragraph.startswith(prefix):
                raise ValueError("unrecognized early-close rule")
            phrases = re.findall(FULL, paragraph[len(prefix) :].split(".")[0])
            dates = {actual_date(d) for d in phrases}
            if (
                not dates
                or len(dates) != len(phrases)
                or any(d.year not in years or d.weekday() >= 5 for d in dates)
            ):
                raise ValueError("unresolved dates in published early-close notice")
            early_notes[label] = dates
    joined = {label: set() for label in early_notes}
    results = {y: {"closed": set(), "early": set()} for y in years}
    if len(records) - 1 != len(EXPECTED) or {r[0] for r in records[1:]} != EXPECTED:
        raise ValueError("holiday list changed; review new closures")
    for row in records[1:]:
        if len(row) != len(header):
            raise ValueError("incomplete official table")
        for y, cell in zip(years, row[1:]):
            entry = results[y]
            note = re.search(r"(\*+)$", cell)
            text = cell[: note.start()].strip() if note else cell.strip()
            if text in ("—", "–", "-"):
                if (
                    row[0] != "New Year's Day"
                    or not note
                    or f"January 1, {y}" not in notes.get(note[1], "")
                    or "no New Year's Day holiday is observed" not in notes[note[1]]
                ):
                    raise ValueError("undocumented nonobservance")
                continue
            m = re.fullmatch(rf"({SHORT})(?: \([^)]*\))?", text)
            if not m:
                raise ValueError("unknown holiday cell: " + text)
            day = actual_date(f"{m[1]}, {y}")
            if day.weekday() >= 5 or str(day) in entry["closed"]:
                raise ValueError("invalid repeat or weekend closure")
            entry["closed"].add(str(day))
            if note:
                if note[1] not in early_notes:
                    raise ValueError("unrecognized early-close rule")
                selected = [d for d in early_notes[note[1]] if d.year == y]
                if (
                    len(selected) != 1
                    or selected[0].weekday() >= 5
                    or str(selected[0]) in entry["early"]
                ):
                    raise ValueError("unresolved or overlapping early-close footnote")
                entry["early"].add(str(selected[0]))
                joined[note[1]].add(selected[0])
    if joined != early_notes:
        raise ValueError("unmatched early-close notice or missing table reference")
    for r in results.values():
        if r["early"] & r["closed"]:
            raise ValueError("early close also marked as holiday")
    return {
        str(y): {k: sorted(v) for k, v in row.items()} for y, row in results.items()
    }


def coverage(body):
    m = re.findall(r"if not 2024 <= d.year <= (20\d\d):", body)
    if len(m) != 1:
        raise ValueError("calendar boundary requires review")
    return int(m[0])


def year_table(year):
    return {
        kind: sorted(d for d in dates if d.startswith(str(year) + "-"))
        for kind, dates in (("closed", frozen.HOLIDAYS), ("early", frozen.EARLY))
    }


def remaining(through):
    end = date(through, 12, 31)
    day = ANCHOR
    count = 0
    while day < end:
        day += timedelta(days=1)
        count += int(frozen.session(day))
    return dict(
        eligible_sessions_through_year=count,
        sessions_requiring_later_calendar=max(0, POLICY["primary_at"] - count),
        primary_sessions=POLICY["primary_at"],
    )


def extension(source, tables, year):
    old = coverage(source)
    if year != old + 1:
        raise ValueError("extension must add exactly the next year")
    if str(year) not in tables:
        raise ValueError(f"official NYSE publication does not cover {year}")
    if tables.get(str(old)) != year_table(old):
        raise ValueError("previous official year missing or differs from registration")
    row = tables[str(year)]
    result = source.replace(
        f"if not 2024 <= d.year <= {old}:", f"if not 2024 <= d.year <= {year}:"
    )
    for key, field in (("HOLIDAYS", "closed"), ("EARLY", "early")):
        # Only insert ISO dates before the closing quote of the matching static registry.
        pattern = r"(" + key + r' = set\(\s*"""[\d\s-]*)(""")'
        result, n = re.subn(
            pattern, lambda m: m[1] + " ".join(row[field]) + "\n" + m[2], result
        )
        if n != 1:
            raise ValueError("unsupported calendar declaration")
    return result


def render_diff(source, next_source):
    return "".join(
        unified_diff(
            source.splitlines(True),
            next_source.splitlines(True),
            fromfile="a/" + REL,
            tofile="b/" + REL,
        )
    )


def fetch():
    raw = subprocess.check_output(
        [
            "/usr/bin/curl",
            "--fail",
            "--silent",
            "--show-error",
            "--proto",
            "=https",
            "--max-time",
            "30",
            URL,
        ]
    )
    return raw


def inspect(raw):
    tables = published(raw)
    source = SOURCE.read_text()
    last = coverage(source)
    for y, row in tables.items():
        if 2024 <= int(y) <= last and row != year_table(int(y)):
            raise ValueError("published dates disagree with frozen calendar: " + y)
    if str(last) not in tables:
        raise ValueError("current horizon not covered by publication")
    return dict(
        checked_utc=datetime.now(timezone.utc).isoformat(),
        url=URL,
        source_sha256=hashlib.sha256(raw).hexdigest(),
        table=tables,
        frozen_calendar_through=last,
        verified_agreement=[y for y in tables if 2024 <= int(y) <= last],
        next_year_published=str(last + 1) in tables,
        **remaining(last),
    )


def main():
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=["audit", "prepare"])
    p.add_argument("--year", type=int)
    p.add_argument("--out", type=Path)
    p.add_argument(
        "--retain", type=Path, help="cache original public source, addressed by SHA-256"
    )
    a = p.parse_args()
    raw = fetch()
    audit = inspect(raw)
    if a.retain:
        a.retain.mkdir(parents=True, exist_ok=True)
        cache = a.retain / (audit["source_sha256"] + ".html")
        try:
            with cache.open("xb") as f:
                f.write(raw)
        except FileExistsError:
            if cache.read_bytes() != raw:
                raise ValueError("archived official receipt changed")
    if a.action == "prepare":
        if not a.year or not a.out:
            p.error(
                "prepare requires --year and a new --out path for a reviewable Git patch"
            )
        src = SOURCE.read_text()
        try:
            patch = render_diff(src, extension(src, audit["table"], a.year))
        except ValueError as e:
            p.exit(2, str(e) + "\n")
        with a.out.open("x") as f:
            f.write(patch)
        audit["patch_sha256"] = hashlib.sha256(patch.encode()).hexdigest()
    print(json.dumps(audit, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
