# ruff: noqa: E501 (long lines in test code)
"""V3-B-02 slice 1: the program's list of used dates says what docs/brain/EXPOSURE-LEDGER.md says. No database.

The ledger is read here, never by the module: the production image has no docs/ folder.
"""

from __future__ import annotations

import calendar
import hashlib
import re
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

import pytest

from swing_trade_ml.brain import five_day, phase_b, phase_b_finish, selection_lab_run, ten_day
from swing_trade_ml.ml import used_dates
from swing_trade_ml.ml.used_dates import ENTRIES, Entry, Use, day_use, period_use
from swing_trade_ml.services.brain_observatory.evidence_index import build_evidence_index

REPO = Path(__file__).resolve().parents[2]
LEDGER = REPO / "docs" / "brain" / "EXPOSURE-LEDGER.md"
SECTIONS = {
    "## Local data (development database)": "local",
    "## Production data (only on the server)": "production",
    "## What is still clean": "still clean",
}
TODAY = date(2027, 1, 1)
HELP = (
    "docs/brain/EXPOSURE-LEDGER.md and ml/used_dates.py differ. After adding a ledger row (a real test run adds its "
    "own), add its entry to ENTRIES with the days it uses. If a day now reads differently, change the stretches in this "
    "test too. Never reword or delete an old row."
)


HEADERS = ("| Dates | Looked at |", "| Period | Status |")


def _rows(text: str) -> list[tuple[str, str]]:
    """Every line with a bar as (section, line), except the known headers and |---| lines: a row cut off from its table
    counts too. An unknown section keeps its own heading."""
    rows, section = [], ""
    for line in text.splitlines():
        if line.startswith("## "):
            section = SECTIONS.get(line.strip(), line.strip())
        elif "|" in line and not line.startswith(HEADERS) and line.strip("|- "):
            rows.append((section, line.rstrip()))
    return rows


def _key(section: str, line: str) -> tuple[str, str, str]:
    return section, line.split("|")[1].strip(), hashlib.sha256(line.encode("utf-8")).hexdigest()


def _differences(text: str) -> tuple[Counter, Counter]:
    """(rows without an entry, entries without a row)."""
    ledger = Counter(_key(s, line) for s, line in _rows(text))
    listed = Counter((e.section, e.dates, e.row_sha256) for e in ENTRIES)
    return ledger - listed, listed - ledger


@pytest.fixture(scope="module")
def ledger() -> str:
    return LEDGER.read_text("utf-8")


# --- the list and the ledger, both ways ---------------------------------------------------------------------------


def test_every_ledger_row_has_one_entry_and_every_entry_one_row(ledger):
    assert _differences(ledger) == (Counter(), Counter()), HELP
    assert ENTRIES


@pytest.mark.parametrize("section", ["local", "production", "still clean"])
def test_a_change_to_the_ledger_is_noticed(ledger, section):
    line = next(row for s, row in _rows(ledger) if s == section)
    added = line.replace("20", "21", 1)
    for changed in (
        ledger.replace(line, line + "\n" + added, 1),  # a new row
        ledger.replace(line, line + "\n" + line, 1),  # the same row twice
        ledger.replace(line, line[:-1] + "edited |", 1),  # an old row reworded
    ):
        assert _differences(changed)[0], section
    assert _differences(ledger.replace(line + "\n", "", 1))[1], "a removed row"


@pytest.mark.parametrize(
    "row", ["| 2027-03-01 | a look | x | 2027-03-02 | y |", "2027-03-01 | a look | x | 2027-03-02 | y"]
)
@pytest.mark.parametrize("before", ["## Production data", "## What is still clean", None])
def test_a_row_cut_off_from_its_table_is_noticed(ledger, before, row):
    """After a blank line, or without its first bar, it is easy to miss on the page; it still records a look."""
    at = ledger.index(before) if before else len(ledger)
    assert _differences(ledger[:at] + f"\n{row}\n\n" + ledger[at:])[0]


def test_a_row_in_a_new_section_is_noticed(ledger):
    more = ledger + "\n## Another place\n\n| Dates | What |\n|---|---|\n| 2026-12-01 | a look |\n"
    assert {k[0] for k in _differences(more)[0]} == {"## Another place"}


def test_each_entry_is_well_formed():
    for e in ENTRIES:
        assert e.reason, e.dates
        for first, last in e.periods:
            assert first <= last, e.dates


def test_each_entry_covers_the_dates_its_row_states():
    """A mistyped date in the list fails here. A month without a day means the whole month."""
    stated = 0
    for e in ENTRIES:
        outside_brackets = re.sub(r"\(.*?\)", "", e.dates)
        for y1, m1, d1, y2, m2, d2 in re.findall(
            r"(\d{4})-(\d\d)(?:-(\d\d))? to (\d{4})-(\d\d)(?:-(\d\d))?", outside_brackets
        ):
            first = date(int(y1), int(m1), int(d1 or 1))
            last = date(int(y2), int(m2), int(d2 or calendar.monthrange(int(y2), int(m2))[1]))
            assert any(a <= first and last <= b for a, b in e.periods), e.dates
            stated += 1
    assert stated >= 36  # the rows of 1 Jan 2027; the pattern still reads them


def test_only_these_rows_use_no_day():
    assert [e.dates for e in ENTRIES if not e.periods] == [
        "15-day Phase B (candidates B1-B3); no data period looked at",
        "2026-10-13",
        "**2026-10-14 onward (prod)**",
    ]


# --- how a day reads -----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("first", "last", "use"),
    [
        (date(2021, 7, 1), date(2021, 7, 31), Use.NOT_KNOWN),
        (date(2021, 8, 1), date(2026, 9, 30), Use.USED),
        (date(2026, 10, 1), date(2026, 10, 9), Use.USED),
        (date(2026, 10, 10), date(2026, 10, 13), Use.USED),
        (date(2026, 10, 14), date(2026, 11, 11), Use.USED),
        (date(2026, 11, 12), TODAY, Use.NOT_KNOWN),
        (TODAY + timedelta(days=1), date(2027, 12, 31), Use.UNUSED),
    ],
)
def test_every_day_of_each_stretch_reads_as_agreed(first, last, use):
    day = first
    while day <= last:
        assert day_use(day, today=TODAY).use is use, day
        day += timedelta(days=1)


@pytest.mark.parametrize("today", [date(2026, 9, 8), date(2026, 11, 11), TODAY, date(2030, 1, 1)])
def test_no_day_up_to_today_is_ever_unused(today):
    day = date(2021, 1, 1)
    while day <= today:
        assert day_use(day, today=today).use is not Use.UNUSED, day
        day += timedelta(days=1)


def test_a_future_day_becomes_not_known_once_it_arrives():
    day = date(2027, 6, 1)
    assert day_use(day, today=day - timedelta(days=1)).use is Use.UNUSED
    assert day_use(day, today=day).use is Use.NOT_KNOWN


def test_an_answer_names_its_ledger_rows_and_a_reason():
    used = day_use(date(2026, 11, 11), today=TODAY)
    assert "2026-10-14 to 2026-11-11 (prod, forward trial)" in used.rows and used.reason
    silent = day_use(date(2026, 12, 1), today=TODAY)
    assert silent.rows == () and "no ledger row" in silent.reason


def test_a_used_day_in_one_place_is_used_everywhere():
    """8 Sep 2026: only local rows cover it. It is the same market, so production's silence does not clear it."""
    day = date(2026, 9, 8)
    covering = {e.section for e in ENTRIES if any(a <= day <= b for a, b in e.periods)}
    assert covering == {"local"} and day_use(day, today=TODAY).use is Use.USED


def test_a_recorded_look_beats_the_calendar(monkeypatch):
    day = date(2028, 1, 3)
    entry = Entry("local", "made up", "0" * 64, ((day, day),), "made up")
    monkeypatch.setattr(used_dates, "ENTRIES", (entry,))
    assert day_use(day, today=TODAY).use is Use.USED


# --- a period: its worst day decides ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("first", "last", "use", "day"),
    [
        (date(2026, 11, 11), date(2027, 3, 1), Use.USED, date(2026, 11, 11)),
        (date(2021, 7, 1), date(2021, 8, 1), Use.USED, date(2021, 8, 1)),
        (TODAY, date(2027, 3, 1), Use.NOT_KNOWN, TODAY),
        (date(2027, 1, 2), date(2027, 3, 1), Use.UNUSED, date(2027, 1, 2)),
        (date(2027, 1, 2), date(2027, 1, 2), Use.UNUSED, date(2027, 1, 2)),
    ],
)
def test_the_worst_day_decides_a_period(first, last, use, day):
    answer = period_use(first, last, today=TODAY)
    assert (answer.use, answer.day) == (use, day)


def test_a_period_that_ends_before_it_starts_is_refused():
    with pytest.raises(ValueError, match="ends before it starts"):
        period_use(date(2027, 3, 2), date(2027, 3, 1), today=TODAY)


# --- the two rows this slice added --------------------------------------------------------------------------------

ADDED = ("**Correction, no new look.**", "**Added late, 2027-01-01.** Scoreboards.")


def _added(ledger: str) -> list[tuple[str, str]]:
    found = [(s, row) for s, row in _rows(ledger) if any(a in row for a in ADDED)]
    assert sorted(s for s, _ in found) == ["local", "production"]
    return found


def test_the_added_rows_trip_no_one_run_guard(ledger):
    """Those programs refuse a run when their marker text is already in the ledger."""
    markers = [
        five_day.LEDGER_MARKER,
        ten_day.LEDGER_MARKER,
        ten_day.RERUN_MARKER,
        phase_b.LEDGER_MARKER,
        phase_b_finish.RESULT_MARKER,
        selection_lab_run.LEDGER_MARKER,
        selection_lab_run.RERUN_MARKER,
    ]
    for _, row in _added(ledger):
        for marker in markers:
            assert marker.split("{")[0].strip() not in row


def test_the_added_rows_show_on_the_evidence_screen(ledger):
    section = next(s for s in build_evidence_index(REPO)["sections"] if s["id"] == "ledger")
    assert section["skipped_rows"] == 0
    shown = [item["what"] for item in section["items"]]
    for text in ADDED:
        assert sum(what.startswith(text.replace("**", "")) for what in shown) == 1
