# ruff: noqa: E501 (ledger cells are quoted whole)
"""Was this day's result already looked at? The used dates of docs/brain/EXPOSURE-LEDGER.md, for programs (V3-B-02).

A test on data that someone has already examined proves nothing. The ledger records every look in prose; this is the
same record as dates, one entry per ledger row. `tests/test_used_dates.py` fails when a row is added, removed or
reworded without its entry. RESEARCH-ONLY: nothing calls it yet, it refuses nothing and reserves no date.

How a day reads:
  USED       some row covers it. One market, so a look at local data uses up the production day too, and the reverse.
  NOT_KNOWN  it is past (or today) and no row covers it. Silence is never "clean": a look may not have been written down.
  UNUSED     it has not happened yet, and no row covers it.

The list is held here and the ledger is never opened: the production image has no docs/ folder. No database, no clock:
the caller passes `today` (the IST date). Where a row is vague the wider reading is taken: "2026-09" means all of it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from enum import StrEnum


class Use(StrEnum):
    USED = "used"
    NOT_KNOWN = "not known"
    UNUSED = "unused"


@dataclass(frozen=True)
class Entry:
    """One ledger row. `dates` is its first cell, `row_sha256` the fingerprint of the whole line without its line ending."""

    section: str  # "local", "production" or "still clean" (the ledger's three tables)
    dates: str
    row_sha256: str
    periods: tuple[tuple[date, date], ...]  # both ends included; empty: the row uses no day
    reason: str


@dataclass(frozen=True)
class Answer:
    use: Use
    day: date  # the day asked about; for a period, the first day that decided the answer
    reason: str
    rows: tuple[str, ...] = ()  # the "Dates" cell of each ledger row that covers the day


def _p(first: str, last: str) -> tuple[date, date]:
    return date.fromisoformat(first), date.fromisoformat(last)


# In ledger order. Add an entry for each new row; never drop or loosen one.
ENTRIES: tuple[Entry, ...] = (
    Entry(
        "local",
        "2021-08 to 2026-09 (all history)",
        "dc7a0979deeada98626957155b0620681fe9fbe55f6b230c4a774aa64829dec1",
        (_p("2021-08-01", "2026-09-30"),),
        "Trained the models and rules",
    ),
    Entry(
        "local",
        "2023-05 to 2025-04",
        "d1c37215324a8851f2c9fa817446cfdbaa8fe5d1a7839dc6877a8b0d0064f618",
        (_p("2023-05-01", "2025-04-30"),),
        "Chose the +8% / -4% / 15-day label",
    ),
    Entry(
        "local",
        "**2023-07-01 to 2025-01-31**",
        "fb67e7f7c7d17915babcf8c898acb8c512db07d2bc26df144b02605e4f1f14ca",
        (_p("2023-07-01", "2025-01-31"),),
        "Frozen walk-forward confirmation, run once",
    ),
    Entry(
        "local",
        "2024-08 to 2026-08 (five periods)",
        "1880fcb4f57040664cba6926ee472ef231facaa9cdc6e3498f69c65939a0e678",
        (_p("2024-08-01", "2026-08-31"),),
        "Extra inputs and market-mood tests",
    ),
    Entry(
        "local",
        "2024-08 to 2026-08 (five periods)",
        "7d54a9abe11cb6d969f9850f0f2e37d87f196a241d3c044ce0690c56a966d8b8",
        (_p("2024-08-01", "2026-08-31"),),
        "Buying after weakness",
    ),
    Entry(
        "local",
        "2025-02-03 to 2025-06-30",
        "b1b0a2af1d86f6e6fb823b0cfe68f2268c387af51dcc77516b63e87f5f2c37bf",
        (_p("2025-02-03", "2025-06-30"),),
        "Horizon grid",
    ),
    Entry(
        "local",
        "2025-08-01 to 2025-12-31",
        "48373c918789a7b38131a8d0e38f204666b00c1df52302d40a9ce87b64b521a6",
        (_p("2025-08-01", "2025-12-31"),),
        "Horizon grid",
    ),
    Entry(
        "local",
        "2026-05-01 to 2026-08-14",
        "5611af78d6929017606d69cc01da1ac8b3334dc644129227616a2f704cf9fedc",
        (_p("2026-05-01", "2026-08-14"),),
        "Horizon grid",
    ),
    Entry(
        "local",
        "2025-02-01 to 2026-08-15",
        "332d7c7186afd22570be2f9bad6fa14838a4f82a83e2545dcc63fde47320a225",
        (_p("2025-02-01", "2026-08-15"),),
        "Ranking diagnostics",
    ),
    Entry(
        "local",
        "2025-10-01 to 2026-08-15",
        "40218085ecf85ff4016878bec11027bce3e2585a00edda1c89792f31c489478f",
        (_p("2025-10-01", "2026-08-15"),),
        "First walk-forward and score reliability",
    ),
    Entry(
        "local",
        "2025-10-01 to 2026-09-17",
        "51d10a84b9b7216b454cde6db5cef2a4328dbf68cdbbdcbdba3f81e1a2ea46fb",
        (_p("2025-10-01", "2026-09-17"),),
        "Portfolio replay",
    ),
    Entry(
        "local",
        "2025-11-02 to 2026-08-16",
        "59caa40419a7d2e2c5da9dc2f9e8d9847ebd7d7251ee53c1e70a9b4859a1b911",
        (_p("2025-11-02", "2026-08-16"),),
        "Calibrated model reliability",
    ),
    Entry(
        "local",
        "2026-07-13 to 2026-08-14",
        "0fc0488823bb91390c1ae7853e2941bcb6dacdfd533cb3147e4abde49dd1dbd9",
        (_p("2026-07-13", "2026-08-14"),),
        "As-of Brain replay",
    ),
    Entry(
        "local",
        "2021-08 to 2026-08-14 (49 stocks)",
        "66d693fa50ebdd6cc52bdefb99a2da7f92ee7ea9261ce5a59e350e748064975e",
        (_p("2021-08-01", "2026-08-14"),),
        "Label against next-open entry",
    ),
    Entry(
        "local",
        "2021-08 to 2026-09 (306 stocks)",
        "03e6c01f6f2be9191ad5d28fb3136fcf568e287ed322e89bedd1e9660e396ac2",
        (_p("2021-08-01", "2026-09-30"),),
        "Large one-day moves",
    ),
    Entry(
        "local",
        "2023-07-01 to 2025-01-31; 2026-07-13 to 2026-08-14",
        "7415aace4e2025d97dcaac691693f69ae913f62b014719cb3f2ec8637fd4d88d",
        (_p("2023-07-01", "2025-01-31"), _p("2026-07-13", "2026-08-14")),
        "Cost stress",
    ),
    Entry(
        "local",
        "2024-08 to 2026-05 (5 bad-market windows)",
        "57a7ea613555256ece33efc297d55bd07ae0e75c988811388cc9512353b7121d",
        (_p("2024-08-01", "2026-05-31"),),
        "Bad-market test",
    ),
    Entry(
        "local",
        "2026-07-13 to 2026-08-14",
        "9a40a25e2c92fbf9d77cf2797662c51f8a101da366b22932b1ecb863dba52ed8",
        (_p("2026-07-13", "2026-08-14"),),
        "Brain modules on and off",
    ),
    Entry(
        "local",
        "2026-07-13 to 2026-08-14",
        "6ddc208828a64982e06c29803fa9a2904cdcb53238d8a8444fa8b2d16c60b359",
        (_p("2026-07-13", "2026-08-14"),),
        "WAIT and AVOID check",
    ),
    Entry(
        "local",
        "2026-07-13 to 2026-09-04 (decisions to 08-14, then 15 settle days)",
        "cffb73d21bd83070fab110bfdb737cb0ae41f1d82acc2fa0ae827de322dfa942",
        (_p("2026-07-13", "2026-09-04"),),
        "Point-in-time replay, settle days included",
    ),
    Entry(
        "local",
        "2022-01-03 to 2026-09-07 (decisions to 2026-08-14; walk-forward picks 2023-07-01 to 2025-01-31 and 2025-10-01 to 2026-08-15)",
        "e81918bfb1e5d3773a64174693efa06869bf58d5c5e704ca57b143e83e1c221d",
        (_p("2022-01-03", "2026-09-07"),),
        "Pause-number check",
    ),
    Entry(
        "local",
        "2023-07-01 to 2025-01-31 (49 stocks)",
        "68ec3b6c0933dfc783d39b7fd8c2b231ce81d63ccace01f647b0bd0e50c3d7fc",
        (_p("2023-07-01", "2025-01-31"),),
        "5-day model test, run once",
    ),
    Entry(
        "local",
        "2023-07-01 to 2025-01-31 (49 stocks)",
        "a28346c4e12718ea6a62a14865c689da0c6328d22e32a4ed6e227b590ff83468",
        (_p("2023-07-01", "2025-01-31"),),
        "10-day model test, run once",
    ),
    Entry(
        "local",
        "2022-06-24 to 2023-06-30 (49 large + 14 mid stocks)",
        "84706c449723988b0c5ea4c5ff74a31f97b534a4fdc50c5a3d1cc6ce39fde206",
        (_p("2022-06-24", "2023-06-30"),),
        "15-day baselines. From 2023-07-01 it counted stocks only, no returns",
    ),
    Entry(
        "local",
        "2023-07-01 to 2025-01-31 (49 stocks)",
        "5a10e79b3d30bfca13cdcf8c6ad4c03d1209993b9a78b54755efb0c82e330f8a",
        (_p("2023-07-01", "2025-01-31"),),
        "Owner's decision on the 10-day test",
    ),
    Entry(
        "local",
        "15-day Phase B (candidates B1-B3); no data period looked at",
        "e81e974fb9e513e70da5e3832aaa4bd56d71a279a324a19be603ac81b74e6ab3",
        (),
        "Phase B never ran: no outcomes were seen",
    ),
    Entry(
        "local",
        "2024-01-01 to 2026-08-27 (52 large stocks; main window 2025-10-28 to 2026-07-21; training from 2021-08)",
        "737e1f84eaf77645e088b12ced01b017350904a5a7b68e0723d106f302bd13ac",
        (_p("2021-08-01", "2026-08-27"),),
        "#219: 5-day large-cap candidates, training from 2021-08 included",
    ),
    Entry(
        "local",
        "2024-01-01 to 2026-08-27 (148 mid and 102 small stocks; main windows 2025-11-14 to 2026-08-06 and 2025-11-21 to 2026-08-13; training from 2021-08)",
        "314c7122d8de0d3fde0a3ec8f42874c69a5bfa6aa19122813573560cdce00742",
        (_p("2021-08-01", "2026-08-27"),),
        "#272 (D1-A): 5-day mid-cap and small-cap candidates, training from 2021-08 included",
    ),
    Entry(
        "local",
        "2024-01-01 to 2026-08-27 (52 large stocks; main window 2025-10-28 to 2026-07-21)",
        "48b7cbf1fa7518b7c1164f96587006eb08a0989d075bc9a839c5df953ed14cea",
        (_p("2024-01-01", "2026-08-27"),),
        "#220: the #219 picks by chart pattern",
    ),
    Entry(
        "local",
        "2025-02-01 to 2026-08-15; 2026-07-13 to 2026-10-31",
        "7d1c5145dc1f97e55c7d49a3db1ba81ec467f0088035bf807efcb97d5c297e4c",
        (_p("2025-02-01", "2026-08-15"), _p("2026-07-13", "2026-10-31")),
        "Scoreboards. Days from 2026-10-14 showed counts only; other rows use those days",
    ),
    Entry(
        "production",
        "2026-09-25 to 2026-10-09",
        "45eff024ebffd91d1747ccb70c5b2eea1b03562c4756aec1a3e162e624346e00",
        (_p("2026-09-25", "2026-10-09"),),
        "Brain decisions and their outcomes were reviewed",
    ),
    Entry(
        "production",
        "2026-10-13",
        "21eba834689958426ff803b7f74b6451dd7c26e1c1a9d9ebca76dcf494b55ec3",
        (),
        "Settings only: no outcomes were seen, which does not prove the day clean",
    ),
    Entry(
        "production",
        "2026-10-14 onward (prod, forward trial)",
        "70bc1a119edda1732963dbd4ff4ae86c213350380ccdb2603d34be847a34a6da",
        (_p("2026-10-14", "2026-10-21"),),
        'Trial results were on screen. "Onward" is read up to the day the row was written; the next row goes on',
    ),
    Entry(
        "production",
        "2026-10-14 to 2026-11-11 (prod, forward trial)",
        "9da56887c673afdb88a0fd5b45297826c6e5006aa963c6747f25f31f4ed53b9e",
        (_p("2026-10-14", "2026-11-11"),),
        "The seal was turned off and trial results became visible",
    ),
    Entry(
        "production",
        "2026-10-14 to 2026-11-11 (prod), correction",
        "0cfffd7f7367575b867ac7eeee5b82f17781af95dcac44bc3f03e994abf0bf51",
        (_p("2026-10-14", "2026-11-11"),),
        'Correction: these days are used, although the last table says "Clean today"',
    ),
    Entry(
        "still clean",
        "2026-09-09 to 2026-09-24 (prod)",
        "ccf09c48d62a0bec0c129777e897cb691cc8311f00ea292effc55a1fe6c2a386",
        (_p("2026-09-09", "2026-09-24"),),
        "The ledger says: treat as not clean",
    ),
    Entry(
        "still clean",
        "2026-09-25 to 2026-10-09 (prod)",
        "595308a11f5d8490194a73d84ee603aacbb9d1117f914f960400dfc0e3163946",
        (_p("2026-09-25", "2026-10-09"),),
        "Outcomes were reviewed on 2026-10-09",
    ),
    Entry(
        "still clean",
        "**2026-10-14 onward (prod)**",
        "bb348638564fe110e1418f1cd5c8c80f0fc7b108755e9ea15133497dd24b446e",
        (),
        'Says "Clean today". Out of date: the production rows above overrule it, so it clears nothing',
    ),
)


def day_use(day: date, *, today: date) -> Answer:
    """How one day reads on `today`."""
    covering = [e for e in ENTRIES if any(first <= day <= last for first, last in e.periods)]
    if covering:
        return Answer(Use.USED, day, covering[0].reason, tuple(e.dates for e in covering))
    if day <= today:
        return Answer(
            Use.NOT_KNOWN, day, "no ledger row covers this day, so nobody can say it was not looked at"
        )
    return Answer(Use.UNUSED, day, "this day has not happened yet")


def period_use(first: date, last: date, *, today: date) -> Answer:
    """How a period reads, both ends included: its worst day decides (used, then not known, then unused)."""
    if last < first:
        raise ValueError(f"The period {first} to {last} ends before it starts.")
    answers = [day_use(first + timedelta(days=n), today=today) for n in range((last - first).days + 1)]
    return next(a for use in Use for a in answers if a.use is use)
