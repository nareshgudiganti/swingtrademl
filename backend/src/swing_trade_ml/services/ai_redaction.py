# ruff: noqa: E501 (long explanatory lines)
"""Privacy scrubbing for any text that could go to a language model (V2-M04-T05 S1, audit section 4a).

`scrub(text)` replaces Indian personal identifiers with fixed placeholders and then runs the project's existing
`redact_text` (configured secrets, URL passwords, JWTs, key=value secrets, e-mail, long tokens). It is a new function next
to that one; `services/brain_observatory/redact.py` is not changed. `states_a_position(text)` spots a person describing their
own holding ("I hold 200 ABC at 2400"): such a question is refused, never scrubbed and sent (audit T5).

Order matters and is tested: a labelled account number is found before the bare 12-digit (ID-shaped) rule, and a mobile
number before both. Nothing here calls a network or reads a setting beyond what `redact_text` already reads.
"""

from __future__ import annotations

import re

from swing_trade_ml.services.brain_observatory.redact import redact_text

PAN, ID, PHONE, ACCOUNT = "[PAN]", "[ID]", "[PHONE]", "[ACCOUNT]"

_PAN = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]{5}[ -]?\d{4}[ -]?[A-Za-z](?![A-Za-z0-9])")
_AADHAAR = re.compile(r"(?<!\d)\d{4}[ -]?\d{4}[ -]?\d{4}(?!\d)")
_PHONE = re.compile(r"(?<![\d+])(?:\+91[ -]?|0)?[6-9]\d{4}[ -]?\d{5}(?!\d)")
_DEMAT = re.compile(r"(?<![A-Za-z0-9])IN\d{14}(?!\d)", re.I)
_ACCOUNT_WORD = re.compile(r"\b(?:account|acct|a/c|ac no|demat|dp id|dp)\b", re.I)
_LONG_DIGITS = re.compile(r"(?<!\d)\d{9,18}(?!\d)")

# "I hold / own / bought ...", "my holding / position / average / portfolio / quantity / entry".
_POSITION = re.compile(
    r"\b(?:i|we)\s+(?:currently\s+|already\s+|still\s+)?(?:hold|own|bought|purchased|am\s+holding|have\s+(?:bought|\d+\s+shares))\b"
    r"|\bmy\s+(?:holdings?|positions?|average|avg|portfolio|quantity|entry|cost\s+price|shares)\b",
    re.I,
)


def states_a_position(text: str) -> bool:
    return bool(_POSITION.search(text or ""))


def scrub(text: str) -> str:
    """The text with PAN, Aadhaar-shaped numbers, mobile numbers, bank and demat account numbers and secrets replaced."""
    out = text or ""
    out = _DEMAT.sub(ACCOUNT, out)
    out = _PHONE.sub(PHONE, out)
    if _ACCOUNT_WORD.search(out):  # a long digit run is an account number only when the text says "account", "a/c" or "demat"
        out = _LONG_DIGITS.sub(ACCOUNT, out)
    out = _AADHAAR.sub(ID, out)
    out = _PAN.sub(PAN, out)
    return redact_text(out)
