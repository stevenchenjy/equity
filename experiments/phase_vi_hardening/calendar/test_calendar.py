"""Round-trip the 2028 publication through the same staging path needed for 2029."""

from datetime import date, timedelta
import re
import unittest
from .calendar_review import (
    SOURCE,
    extension,
    published,
    year_table,
    remaining,
    render_diff,
)


def example_page():
    # Synthetic source formatting, using the factual two-year closing schedule.
    names = [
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
    ]
    cols = [
        [
            date.fromisoformat(d).strftime("%A, %B %d").replace(" 0", " ")
            for d in year_table(y)["closed"]
        ]
        for y in (2027, 2028)
    ]
    cols[1].insert(0, "—*")
    cols[1][6] += "**"
    cols[0][8] += "***"
    cols[1][8] += "***"
    rows = "".join(
        "<tr><td>" + n + "</td><td>" + x + "</td><td>" + y + "</td></tr>"
        for n, x, y in zip(names, *cols)
    )
    pre = (
        "Each market will close early at 1:00 p.m. (1:15 p.m. for eligible options) on "
    )
    return (
        "<section><table><tr><th>Holiday</th><th>2027</th><th>2028</th></tr>"
        + rows
        + "</table>"
        + "<p>* Because the holiday falls on Saturday, January 1, 2028, no New Year's Day holiday is observed.</p>"
        + "<p>** "
        + pre
        + "Monday, July 3, 2028.</p><p>*** "
        + pre
        + "Friday, November 26, 2027, and Friday, November 24, 2028.</p></section>"
    ).encode()


class PublishedCalendar(unittest.TestCase):
    def test_stages_only_next_year_and_preserves_old_session_and_cutoff(self):
        src = SOURCE.read_text()
        trimmed = re.sub(r"2028-\d\d-\d\d\s*", "", src).replace(
            "d.year <= 2028", "d.year <= 2027"
        )
        yr = published(example_page())
        self.assertEqual(yr, {str(y): year_table(y) for y in (2027, 2028)})
        staged = extension(trimmed, yr, 2028)
        local = {}
        exec(compile(staged, "<candidate calendar>", "exec"), local)
        baseline = {}
        exec(compile(src, "<frozen calendar>", "exec"), baseline)
        d = date(2024, 1, 1)
        while d.year <= 2028:
            self.assertEqual(local["session"](d), baseline["session"](d), str(d))
            self.assertEqual(str(d) in local["EARLY"], str(d) in baseline["EARLY"])
            d += timedelta(days=1)
        self.assertEqual(local["regular"]("2028-11-24T13:00:00-05:00")[1], True)
        self.assertEqual(local["settlement_date"](date(2028, 7, 3)), "2028-07-05")
        self.assertTrue(
            render_diff(trimmed, staged).startswith(
                "--- a/experiments/phase_vi/execution/calendar_clock.py"
            )
        )
        with self.assertRaises(ValueError):
            local["session"](date(2029, 1, 2))

    def test_real_coverage_and_unpublished_year(self):
        src = SOURCE.read_text()
        yr = published(example_page())
        self.assertEqual(remaining(2028)["eligible_sessions_through_year"], 522)
        with self.assertRaisesRegex(ValueError, "does not cover"):
            extension(src, yr, 2029)
        with self.assertRaisesRegex(ValueError, "exactly the next"):
            extension(src, yr, 2030)

    def test_changed_hours_unknown_cell_missing_row_and_weekday(self):
        for old, new in [
            (b"1:00 p.m.", b"2:00 p.m."),
            (b"Friday, January 1", b"Monday, January 1"),
            (b"Good Friday", b"Unknown holiday"),
            (b"November 24, 2028", b"November 24, 2027"),
            ("—*".encode(), b"TBD"),
        ]:
            with self.subTest(old=old), self.assertRaises(ValueError):
                published(example_page().replace(old, new))

    def test_orphaned_published_early_close_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "unmatched early-close"):
            published(
                example_page().replace(
                    b"Thursday, November 23***", b"Thursday, November 23"
                )
            )

    def test_refuses_revision_to_overlapping_year(self):
        src = SOURCE.read_text().replace("d.year <= 2028", "d.year <= 2027")
        yr = published(example_page())
        yr["2027"]["early"] = []
        with self.assertRaisesRegex(ValueError, "differs"):
            extension(src, yr, 2028)
