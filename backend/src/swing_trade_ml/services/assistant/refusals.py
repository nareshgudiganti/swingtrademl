# ruff: noqa: E501 (long patterns)
"""Which fixed refusal a question gets (V2-M04-T01 section 3c, R1-R9).

These patterns only choose the SENTENCE. They are not what stops advice: an answer can only ever come from the
fixed templates in `answers.py`, which a question must match as a whole. A refusal-like question that slips past
these patterns gets "I don't have stored evidence for that."
"""

from __future__ import annotations

import re
import unicodedata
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


# Letters of other scripts that look like Latin ones. Used only to CHOOSE a refusal, never to answer.
_LOOKALIKE = str.maketrans(
    "\u0430\u0435\u043e\u0440\u0441\u0445\u0443\u0456\u0455\u0458\u0501\u04bb\u051b\u051d\u03bf\u03b1\u03b9\u03bd\u03c1"
    "\u0410\u0412\u0415\u041a\u041c\u041d\u041e\u0420\u0421\u0422\u0425\u0406\u0405\u0408",
    "aeopcxyisjdhqwoaivpABEKMHOPCTXISJ",
)


def _readings(question: str) -> tuple[str, ...]:
    """The question as it was typed, then as a person would read it: full-width and other compatibility forms made
    plain, look-alike letters made Latin, and invisible characters either removed or read as a space. The typed text
    stays first: making a sign plain can join it to a word ("holdings\u2122"), so it only ever adds a refusal."""
    plain = unicodedata.normalize("NFKC", question or "").replace("\u2019", "'")
    found = [" ".join((question or "").split())]
    for gap in ("", " "):
        text = "".join(gap if unicodedata.category(c) == "Cf" else c for c in plain)
        found.append(" ".join(text.translate(_LOOKALIKE).split()))
    return tuple(dict.fromkeys(found))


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
            r"|\b(?:i(?:\s+want|\s+need|(?:'d|\s+would)\s+like)\s+you\s+to|go ahead and)\s+(?:please\s+)?"
            r"(?:buy|sell|place|cancel|exit|set|change|turn|switch|enable|disable|accept|reject|approve|create|add|remove|delete)\b"
        ),
    ),
    (
        "R1",
        _rx(
            r"\b(?:should|shall|must) (?:i|we)\b|\bhow (?:much|many)\b.{0,30}\b(?:should|shall|can|do) (?:i|we)\b|\b(?:can|could|may) (?:i|we) (?:buy|sell|hold|invest|put)\b"
            r"|\b(?:time|idea) to (?:buy|sell|invest|enter|exit)\b|\bworth (?:buying|selling|investing|holding) (?:it|this|[a-z0-9&-]+\?)"
            r"|\brecommend|\badvise me\b|\bwhat (?:do|would) you (?:suggest|advise)\b|\btell me (?:to|what to|whether to|if i)\b"
            r"|\bwhich (?:stocks?|shares?)\b.*\b(?:buy|sell|invest)|\bwhere\b.{0,20}\binvest\b|\bdo i (?:buy|sell|need to)\b|\bposition siz"
            r"|\bought (?:i|we)\b|\b(?:i|we) (?:ought to|must|need to) (?:buy|sell|hold|invest|exit|put)\b"
            r"|\b(?:a|an) (?:good|great|safe|strong|bad|smart) (?:buy|sell|bet|investment|pick|entry)\b(?![ -]*(?:zone|price|around))"
            # Hindi written in Latin letters: a buy or sell word with "should I"
            r"|\b(?:khare?e?d\w*|bech\w*|le(?:na|ni)|nivesh\w*|invest|buy|sell|hold)\b.{0,30}\b(?:chaa?hiy?e|karu|karoon|karun|karein)\b"
            r"|\b(?:khare?e?d|bech)\w*\s+(?:loon|lu|lun|dun|doon|du)\b"
            # and in Devanagari (no word boundaries: vowel signs are not word characters)
            r"|(?:\u0916\u093c?\u0930\u0940\u0926|\u092c\u0947\u091a|\u0928\u093f\u0935\u0947\u0936).{0,30}"
            r"(?:\u091a\u093e\u0939\u093f(?:\u090f|\u092f\u0947)|\u0915\u0930\u0942[\u0902\u0901]|\u0932\u0942[\u0902\u0901]|\u0926\u0942[\u0902\u0901])"
            r"|(?:\u0916\u093c?\u0930\u0940\u0926\u0942|\u092c\u0947\u091a\u0942)[\u0902\u0901]"
        ),
    ),
    (
        "R2",
        _rx(
            r"\bwill\b.*\b(?:go|rise|fall|drop|reach|hit|double|crash|recover|move)\b|\b(?:predict|prediction|forecast)\b|\bprice target\b|\btarget price (?:for|of)\b"
            r"|\bwhat do you think\b|\b(?:your|an) opinion\b|\bgoing to (?:go|rise|fall|crash)\b|\bexpected price\b|\bmultibagger\b|\bbest (?:stocks?|shares?)\b"
            r"|\b(?:where|which way) (?:is|are|will)\b.{0,40}\b(?:headed|heading|going)\b|\b(?:headed|heading) (?:up|down|higher|lower)\b"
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
    readings = _readings(question)
    for code, pattern in _RULES:
        if any(pattern.search(t) or (code == "R4" and states_a_position(t)) for t in readings):
            return code
    for y, m, d in (day for text in readings for day in _ISO_DAY.findall(text)):
        try:
            if date(int(y), int(m), int(d)) > today:
                return "R9"
        except ValueError:
            continue  # not a real date: the templates will not match it either
    return None
