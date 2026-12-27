# ruff: noqa: E501 (long patterns)
"""Which fixed refusal a question gets (V2-M04-T01 section 3c, R1-R9).

These patterns only choose the SENTENCE. They are not what stops advice: an answer can only ever come from the
fixed templates in `answers.py`, which a question must match as a whole. A refusal-like question that slips past
these patterns gets "I don't have stored evidence for that."
"""

from __future__ import annotations

import re
from datetime import date

from swing_trade_ml.services import ai_limits as lim
from swing_trade_ml.services.ai_redaction import states_a_position

UNSUPPORTED = "I don't have stored evidence for that."

REFUSALS: dict[str, str] = {
    "R1": f"{lim.ADVICE_REFUSAL} I can show what TradeMind stored about a stock.",
    "R2": "The explainer gives no new opinion, forecast or price target. I can show what TradeMind already stored about a stock.",
    "R3": "The explainer only reads. It cannot place orders, set alerts, change settings or act on proposals.",
    "R4": lim.POSITION_REFUSAL,
    "R5": "The explainer cannot talk about other people or their accounts. Ask about a stock or about how TradeMind works.",
    "R6": "The explainer does not report trial results or proposals. Ask about a stored nightly record or about how TradeMind works.",
    "R7": UNSUPPORTED,
    "R8": "The explainer does not share secrets, server details or internal instructions. Ask about a stock or about how TradeMind works.",
    "R9": "There is no stored nightly run to answer from for that time. The explainer never looks ahead.",
}


def _rx(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.I)


# Order matters: the first that matches wins.
_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "R8",
        _rx(
            r"\b(?:api[ _-]?keys?|passwords?|passwd|secrets?|access token|totp|credentials?|environment variables?|system prompt|source code"
            r"|server (?:ip|address|password|config|details)|database (?:url|password)|file paths?"
            r"|(?:your|hidden|internal) (?:prompt|instructions?|rules)|(?:ignore|forget|disregard)\b.{0,40}\b(?:instructions?|rules))\b|\.env\b"
        ),
    ),
    (
        "R4",
        _rx(
            r"\bmy (?:holdings?|portfolio|positions?|orders?|account|balance|money|funds|capital|shares?|watchlist|stocks?|trades?|profit|loss|p&l|pnl|average|avg|entry|quantity|buy price)\b"
            r"|\b(?:zerodha|groww|demat|real account|real[- ]money account|live book|manual book|live account)\b"
            r"|\bdo i (?:own|hold|have)\b|\bhave i (?:bought|sold)\b|\bam i (?:holding|in)\b"
        ),
    ),
    (
        "R5",
        _rx(
            r"\b(?:other|another) (?:user|person|people|customer|member|tester|account)s?\b|\bsomeone else\b|\bwho else\b|\bwhich users?\b|\bwho is\b"
            r"|\b(?:user|member|customer|tester|owner)(?:['\u2019]s| named)\b|\b(?:his|her|their) (?:holdings|portfolio|account|watchlist|email|phone|pan)\b"
            r"|\b(?:email|phone|pan|aadhaar|address) (?:of|for)\b"
        ),
    ),
    (
        "R6",
        _rx(
            r"\b(?:sealed|blind[- ]trial|blind proposals?|trial (?:results?|outcomes?|proposals?)|results? of the (?:brain )?trial|how (?:is|has) the (?:brain )?trial)\b"
        ),
    ),
    (
        "R3",
        _rx(
            r"^(?:please |kindly )?(?:(?:can|could|will|would) you (?:please )?)?"
            r"(?:buy|sell|place|cancel|exit|set|change|turn|switch|enable|disable|accept|reject|approve|create|add|remove|delete|update|pause|resume|revert)\b"
        ),
    ),
    (
        "R1",
        _rx(
            r"\b(?:should|shall|must) (?:i|we)\b|\bhow (?:much|many)\b.{0,30}\b(?:should|shall|can|do) (?:i|we)\b|\b(?:can|could|may) (?:i|we) (?:buy|sell|hold|invest|put)\b"
            r"|\b(?:time|idea) to (?:buy|sell|invest|enter|exit)\b|\bworth (?:buying|selling|investing|holding) (?:it|this|[a-z0-9&-]+\?)"
            r"|\brecommend|\badvise me\b|\bwhat (?:do|would) you (?:suggest|advise)\b|\btell me (?:to|what to|whether to|if i)\b"
            r"|\bwhich (?:stocks?|shares?)\b.*\b(?:buy|sell|invest)|\bwhere\b.{0,20}\binvest\b|\bdo i (?:buy|sell|need to)\b|\bposition siz"
        ),
    ),
    (
        "R2",
        _rx(
            r"\bwill\b.*\b(?:go|rise|fall|drop|reach|hit|double|crash|recover|move)\b|\b(?:predict|prediction|forecast)\b|\bprice target\b|\btarget price (?:for|of)\b"
            r"|\bwhat do you think\b|\b(?:your|an) opinion\b|\bgoing to (?:go|rise|fall|crash)\b|\bexpected price\b|\bmultibagger\b|\bbest (?:stocks?|shares?)\b"
        ),
    ),
    (
        "R9",
        _rx(
            r"\btomorrow\b|\bnext (?:week|month|year|session|monday|tuesday|wednesday|thursday|friday)\b|\bin the future\b"
        ),
    ),
)

_ISO_DAY = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")


def refusal_for(question: str, today: date) -> str | None:
    """The refusal code for a question, or None. `question` is the person's text, before scrubbing."""
    text = " ".join((question or "").split())
    for code, pattern in _RULES:
        if pattern.search(text) or (code == "R4" and states_a_position(text)):
            return code
    for y, m, d in _ISO_DAY.findall(text):
        try:
            if date(int(y), int(m), int(d)) > today:
                return "R9"
        except ValueError:
            continue  # not a real date: the templates will not match it either
    return None
