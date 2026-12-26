"""V2-M01-T07 decision D2 on screen (TM-046): the label beside evidence from past runs that have no
same-session record of the stock list (score_evidence_barrier.json, score_reliability.json).

Words only: no rule, no database, no imports. It is kept apart from the research-validity rule, which live
code must never ask. One wording, set here; screens print it as sent. No number, word or decision reads it.
"""

PAST_TEST_NOTE = (
    "Past test only. The stock list was not recorded on those days, so this is not proof of how the "
    "score performs."
)


def past_test_label() -> dict[str, str]:
    """The two display fields added beside past-test evidence."""
    return {"research_status": "diagnostic_only", "research_note": PAST_TEST_NOTE}
