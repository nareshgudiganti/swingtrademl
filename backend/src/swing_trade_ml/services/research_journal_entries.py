# ruff: noqa: E501 (quotes are kept whole so they can be found in their documents)
"""The research journal's records (V2-M05-T02): descriptive notes and data limitations from past research.

Changed only by a reviewed commit: there is no table and no way to write one from the app.
`services/research_journal.py` checks every record when it is read; `tests/test_brain_observatory_research_journal.py`
checks the real ones against the repository. To add one, copy a record and give it the next id. Rules:

  - `text` only describes. No advice, prediction, activation or claim that something is proven.
  - Every number in `text` and `data` must also be in one of the quotes. Nothing is computed here.
  - `quote` is copied from the source (bold and code marks and line breaks may be left out).
  - Sources are merged documents under docs/brain or docs/model-audit. Never sealed or unreleased results.
  - Never delete a record. Mark it "superseded" or "withdrawn" and say why in `validity_note`.

`date` is the date of the source record. A synthetic record has no market period.
"""

_TD = "docs/brain/evidence/td_v1/ten_day_2023-07-01_2025-01-31.md"
_FD = "docs/brain/evidence/fd_v1/five_day_2023-07-01_2025-01-31.md"
_WIDER = "docs/brain/evidence/wider_universe_data_check_2026-10-12.md"
_LOOKAHEAD = "docs/brain/evidence/lookahead-audit-2026-10-20.md"
_INPUTS = "docs/model-audit/2026-12-03-272-input-verification.md"
_REPLAY = "docs/brain/evidence/asof_replay_2026-07-13_2026-08-14.md"
_SX5 = "docs/brain/SX5-RUN.md"


def _record(rid, date, kind, text, data, data_type, period, sources, superseded=""):
    start, end = period or (None, None)
    return {
        "id": rid,
        "date": date,
        "kind": kind,
        "text": text,
        "data": data,
        "data_type": data_type,
        "period_from": start,
        "period_to": end,
        "validity": "superseded" if superseded else "as_recorded",
        "validity_note": superseded,
        "sources": [{"path": p, "quote": q} for p, q in sources],
    }


ENTRIES: list[dict] = [
    _record(
        "RJ-001",
        "2026-11-02",
        "observation",
        "The 10-day model failed its history test. Its daily best 5 did not beat buying every stock, and the trades lost money after costs.",
        "Today's 49 watchlist stocks, daily prices",
        "historical",
        ("2023-07-01", "2025-01-31"),
        [
            (_TD, "Picks beat every stock: fail (8 of 21 eligible folds; lower bound -0.31%)."),
            (_TD, "Trades made money after costs: fail (average per trade -0.34%; 1980 finished ideas)."),
            (_TD, "Stocks: 49 (today's watchlist: survivor bias). Folds: 21."),
            (_TD, "Rule: reach +6% before -3.5% within 10 trading days."),
            (
                _TD,
                "Ranking and trading are different questions. The first part asks whether the model's best 5 beat every stock",
            ),
        ],
    ),
    _record(
        "RJ-002",
        "2026-10-26",
        "observation",
        "The 5-day strategy showed no evidence of skill and no profit in its history test.",
        "Today's 49 watchlist stocks, daily prices",
        "historical",
        ("2023-07-01", "2025-01-31"),
        [
            (_FD, "5-day verdict: No evidence of skill and no profit for the 5-day strategy."),
            (_FD, "| Universe | 49 watchlisted stocks (today's list: survivor bias) |"),
        ],
    ),
    _record(
        "RJ-003",
        "2026-10-12",
        "limitation",
        "The stored price history holds only shares that are listed today. Companies that were delisted or merged are missing, so tests on this history leave them out.",
        "Daily prices of 306 shares in the local database",
        "historical",
        ("2021-08-05", "2026-09-07"),
        [
            (_WIDER, "The 306 are shares listed today. Names that were delisted or merged are not here."),
            (_WIDER, "Survivorship cannot be fixed with this data."),
            (_WIDER, "Calendar: 5 Aug 2021 to 7 Sep 2026"),
        ],
    ),
    _record(
        "RJ-004",
        "2026-10-20",
        "limitation",
        "There was no record of splits, bonuses or other company events, so some large one-day price moves may be unadjusted.",
        "Daily prices in the local database",
        "historical",
        ("2021-08-05", "2026-09-07"),
        [
            (_LOOKAHEAD, "no corporate-action table; 5 suspicious one-day moves > 35% seen (audit F-07)"),
            (_WIDER, "Some may be unadjusted splits or demergers. The adjusted-price layer is deferred."),
            (_WIDER, "Calendar: 5 Aug 2021 to 7 Sep 2026"),
        ],
        superseded="An audit of company events dated 2026-11-03 is now in docs/brain/evidence/corporate_actions/corporate_actions_audit.md. It found splits and bonuses already adjusted in these prices, and demergers not fully adjusted.",
    ),
    _record(
        "RJ-005",
        "2026-12-03",
        "limitation",
        "One model input, obv_slope, is worked out one way in training and another way when stocks are scored. A score made today is not on the same basis the model learned from.",
        "The obv_slope input of the live scoring models",
        "historical",
        ("2026-10-05", "2026-12-03"),
        [
            (
                _INPUTS,
                "obv_slope differs between training and scoring. Training: 10-day OBV change divided by the 20-day average OBV level, on the stock's full history. Scoring today: divided by the 20-day average volume, on the newest 400 bars",
            ),
            (
                "docs/model-audit/2026-11-24-score-trace-and-obv-slope.md",
                "from commit fcaef35 (2026-10-05 21:28:16 IST)",
            ),
        ],
    ),
    _record(
        "RJ-006",
        "2026-10-12",
        "limitation",
        "A replay of past days could not test the risk check: it read today's account, so every idea was marked as blocked and the account side of the replay is empty.",
        "Replayed brain ideas on the local database",
        "historical",
        ("2026-07-13", "2026-08-14"),
        [
            (
                _REPLAY,
                'The risk gate in a replay reads today\'s portfolio, so all 561 ideas were "blocked by the risk check" and the portfolio track is empty.',
            ),
        ],
    ),
    _record(
        "RJ-007",
        "2026-11-07",
        "limitation",
        "The sector challenger tool had been tested on made-up data only. Nothing is known from it about real prices.",
        "Test rows for the sector challenger tool",
        "synthetic",
        None,
        [
            (_SX5, "Status: built and tested on SYNTHETIC data only"),
            (_SX5, "Never run on real data."),
        ],
    ),
]
