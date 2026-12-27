# ruff: noqa: E501 (long plain-English sentences)
"""One question to one fixed-template answer (TM-062 stage 1). Contract: docs/ai/v2-tracker/audits/V2-M04-T01.md.

Order: length -> refusal -> scrub -> in-flight slot -> daily count -> template. The switch and the owner check
are the route's (api/v1/endpoints/assistant.py).

Rules this module keeps:
- A question must match a template as a whole. Nothing of the question is repeated in an answer, stored or logged.
- Every factual sentence carries a source id supplied here; `compose` refuses the whole answer otherwise.
- Stock and market evidence comes only from the existing point-in-time reads (stock_intelligence.detail,
  stock_profile_context, company_filings) with a known-at time, always the paper book. Nothing is scored or decided.
- Outcomes and results are never read into an answer, sealed or not.
- Stored free text is shown only as a quote, scrubbed. A line the shared advice filter recognises is withheld;
  the filter cannot recognise every such line, and quoted text is the source's own words.
- A stock question names the company that carried the symbol on the asked day, and each stored line carries the
  name that company had on the line's own day, saying so when it differs from the one asked about.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time
from itertools import groupby
from typing import Any

from sqlalchemy.orm import Session

from swing_trade_ml.core.logging import get_logger
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.services import (
    ai_limits as lim,
)
from swing_trade_ml.services import (
    company_filings,
    identity,
    stock_intelligence,
    stock_profile_context,
)
from swing_trade_ml.services.ai_pipeline import gives_advice
from swing_trade_ml.services.ai_redaction import scrub
from swing_trade_ml.services.assistant import glossary
from swing_trade_ml.services.assistant.refusals import REFUSALS, UNSUPPORTED, refusal_for
from swing_trade_ml.services.brain_golive import stage as brain_stage

log = get_logger(__name__)

DISCLAIMER = "Ideas are for learning, not investment advice. This is an explanation of what TradeMind stored, not a recommendation for you."
NO_REASONS_NOTE = "The reasons behind a stored word are not part of the evidence the explainer reads. The stock page shows them."
QUOTE_WITHHELD = "One stored line is not shown here because it reads like advice."
QUOTE_NOTE = "Quoted text is the company's own words, not TradeMind's."
RESEARCH_ONLY = "Research only: not a recommendation."  # the wording stored research records carry
MAX_QUOTE_CHARS = 300
BOOK = "paper"  # pinned: the explainer never reads another book


@dataclass(frozen=True)
class Source:
    id: str
    label: str
    as_of: date | None


@dataclass(frozen=True)
class Sentence:
    text: str
    source: str | None


@dataclass
class Draft:
    """Sentences plus the sources THIS server supplied for them."""

    sentences: list[Sentence] = field(default_factory=list)
    sources: dict[str, Source] = field(default_factory=dict)
    as_of: date | None = None
    note: str | None = None

    def add(self, source: Source, *texts: str) -> None:
        self.sources[source.id] = source
        self.sentences.extend(Sentence(t, source.id) for t in texts)
        if source.as_of is not None and (self.as_of is None or source.as_of > self.as_of):
            self.as_of = source.as_of


@dataclass(frozen=True)
class Reply:
    status: str  # answered | refused | unsupported | limit | unavailable
    kind: str | None
    answer: str
    sentences: list[Sentence] = field(default_factory=list)
    sources: list[Source] = field(default_factory=list)
    as_of: date | None = None
    note: str | None = None
    disclaimer: str = DISCLAIMER


def _unsupported() -> Reply:
    return Reply("unsupported", "R7", UNSUPPORTED)


def _refused(code: str) -> Reply:
    return Reply("refused", code, REFUSALS[code])


def compose(kind: str, draft: Draft) -> Reply:
    """The answer, only if every sentence cites a supplied source. Trimmed to the answer cap: neighbouring
    sentences of one source (a stored word and its caveats) are kept or dropped together."""
    if not draft.sentences or any(not s.source or s.source not in draft.sources for s in draft.sentences):
        return _unsupported()
    kept: list[Sentence] = []
    size = 0
    for _source, group in groupby(draft.sentences, key=lambda s: s.source):
        block = list(group)
        size += sum(len(s.text) + 1 for s in block)
        if size > lim.MAX_ANSWER_CHARS:
            break
        kept.extend(block)
    if not kept:
        return _unsupported()
    used = {s.source for s in kept}
    sources = [v for k, v in draft.sources.items() if k in used]
    return Reply("answered", kind, " ".join(s.text for s in kept), kept, sources, draft.as_of, draft.note)


# ------------------------------------------------------------------------------------------------ templates


def _day(d: date) -> str:
    return f"{d.day} {d:%b %Y}"


def _quote(text: str | None) -> str | None:
    """Stored free text as it may be shown inside quotes; None when there is nothing to show."""
    clean = " ".join(scrub(text or "").split()).replace('"', "'")
    if not clean:
        return None
    return clean if len(clean) <= MAX_QUOTE_CHARS else clean[:MAX_QUOTE_CHARS].rstrip() + "..."


def _split(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?])\s+", text) if s]


def _term(key: str) -> Draft:
    draft = Draft()
    label = glossary.TERMS[key][0]
    draft.add(
        Source(f"glossary:{key}", f"TradeMind glossary: {label}", None),
        *_split(f"{label}: {glossary.term_text(key)}"),
    )
    return draft


def _rules() -> Draft:
    n = glossary.numbers()
    draft = Draft()
    draft.add(
        Source("rules:brain_plan", "TradeMind trading rules: the brain's plan", None),
        f"The plan's target is +{n['target']}% above the buy price.",
        f"The stop-loss is {n['stop']}% below the buy price.",
        f"Half is sold at +{n['half']}%.",
        f"A trade is planned to last at most {n['days']} trading days.",
    )
    draft.add(
        Source("rules:risk_limits", "TradeMind trading rules: risk limits", None),
        f"New buys are paused when the account falls {n['drawdown']}% below its highest value.",
    )
    return draft


def _help(source_id: str, label: str, text: str) -> Draft:
    draft = Draft()
    draft.add(Source(source_id, label, None), *_split(text))
    return draft


def _market_sentences(draft: Draft, market: dict[str, Any]) -> None:
    if market.get("status") != "available" or not market.get("mode"):
        return
    day = date.fromisoformat(market["run_date"])
    source = Source(f"run:{market['run_id']}", "Stored nightly Brain run, paper book", day)
    draft.add(source, f"As of {_day(day)}, the stored nightly run had the market mode {market['mode']}.")
    headline = _quote(market.get("reason"))
    if headline is not None:
        draft.add(
            source, QUOTE_WITHHELD if gives_advice(headline) else f'The stored headline reads: "{headline}".'
        )


def _market(db: Session, now: datetime) -> Reply:
    market = stock_profile_context.context_for(db, None, now=now, owner=True, known_by=now, book=BOOK)[
        "market_context"
    ]
    if market["status"] == "no_run":
        return _refused("R9")
    draft = Draft()
    _market_sentences(draft, market)
    return compose("market", draft)


def _practice_mode(db: Session) -> Reply:
    """The stored stage decides the words; the tour's "practice mode" text only while that is the stage."""
    stage = brain_stage.current_stage(db)
    if stage == "shadow":
        label, body = glossary.HELP["practice_mode"]
        return compose("help", _help("help:practice_mode", f"How TradeMind works: {label}", body))
    return compose("help", _help(f"stage:{stage}", "The brain's stored stage", brain_stage.PLAIN[stage]))


def _brain_sentences(draft: Draft, symbol: str, item: dict[str, Any], research_only: bool) -> None:
    day, h = item["session_date"], item["horizon_days"]
    source = Source(
        f"brain:{item['provenance']['run_id']}:{item['provenance']['id']}",
        "Stored nightly Brain run, paper book",
        day,
    )
    if item["word"] is None:
        draft.add(
            source,
            f"As of {_day(day)}, the stored nightly run had no word for {symbol} on the {h}-day window.",
        )
    else:
        draft.add(
            source,
            f"As of {_day(day)}, the stored nightly run marked {symbol} {item['word']} for the {h}-day window.",
        )
    if research_only:
        draft.add(source, RESEARCH_ONLY)
    proof = glossary.EVIDENCE_TEXT.get(item["evidence_status"], glossary.EVIDENCE_TEXT["missing"])
    draft.add(source, f"Proof behind this line: {proof}.")
    if item.get("research_note"):
        draft.add(source, *_split(item["research_note"]))
    if item["score"] is not None:
        draft.add(
            source,
            f"Its model score then was {round(item['score'] * 100)} out of 100, which ranks stocks and is not a chance of winning.",
        )
    if item["stale"]:
        draft.add(source, f"This stored line is older than its {h}-day window.")


def _record_sentences(draft: Draft, symbol: str, item: dict[str, Any]) -> None:
    day, h = item["session_date"], item["horizon_days"]
    source = Source(f"record:{item['provenance']['id']}", "Stored research record", day)
    word = item["decision"]
    if word is None:
        draft.add(
            source, f"As of {_day(day)}, a {h}-day research record is stored for {symbol}, without a word."
        )
    else:
        draft.add(
            source, f"As of {_day(day)}, the {h}-day research record for {symbol} stored the word {word}."
        )
    draft.add(source, item["label"])
    if item.get("research_note"):
        draft.add(source, *_split(item["research_note"]))
    if item["stale"]:
        draft.add(source, f"This stored record is older than its {h}-day window.")


def _stock(db: Session, symbol: str, day: date | None, now: datetime) -> Reply:
    today = now.astimezone(IST).date()
    # A past day is read as it was known at the end of that day; today is read as known now.
    at = now if day is None or day >= today else datetime.combine(day, time(23, 59, 59, 999999), tzinfo=IST)
    market = stock_profile_context.context_for(db, None, now=at, owner=True, known_by=at, book=BOOK)[
        "market_context"
    ]
    if market["status"] == "no_run":
        return _refused("R9")
    # The company that carried the symbol on the asked day. Only when nobody did: today's holder, and the answer
    # says what it was listed as then. No name for that day means no answer.
    asked = at.astimezone(IST).date()
    security_id = identity.resolve(db, symbol=symbol, on_date=asked)
    if security_id is None and asked != today:
        security_id = identity.resolve(db, symbol=symbol, on_date=today)
    ref = None if security_id is None else identity.get_ref(db, security_id, on_date=asked)
    if ref is None or not ref.symbol:
        return _unsupported()
    found = stock_intelligence.detail(db, security_id, now=at, known_by=at, book=BOOK, include_research=True)
    if found is None:
        return _unsupported()
    draft = Draft()
    explained: set[tuple[date, str]] = set()
    for block in found["horizons"].values():
        item = block.get("brain_latest") or block["latest"]
        if item is None:
            continue
        # the line is named as of its own day: it can be from before a rename or a symbol's change of hands
        day = item["session_date"]
        then = identity.get_ref(db, security_id, on_date=day)
        if then is None or not then.symbol:
            return _unsupported()
        if then.symbol != symbol and (day, then.symbol) not in explained:
            explained.add((day, then.symbol))
            draft.add(
                Source(f"identity:{security_id}", "TradeMind stock name records", None),
                f"The stock asked about as {symbol} was listed as {then.symbol} on {_day(day)}.",
            )
        if block.get("brain_latest") is not None:
            _brain_sentences(draft, then.symbol, item, block["research_only"])
        else:
            _record_sentences(draft, then.symbol, item)
    if not draft.sentences:
        return _unsupported()
    stock_day = draft.as_of
    _market_sentences(draft, market)
    draft.as_of = stock_day  # the answer is about the stock: its own day, not the market run's
    draft.note = NO_REASONS_NOTE
    return compose("stock", draft)


def _announcements(db: Session, symbol: str, now: datetime) -> Reply:
    today = now.astimezone(IST).date()
    security_id = identity.resolve(db, symbol=symbol, on_date=today)
    ref = None if security_id is None else identity.get_ref(db, security_id, on_date=today)
    if ref is None or not ref.symbol:
        return _unsupported()
    block = company_filings.build_view(db, ref.symbol, today, now=now)["announcements"]
    draft = Draft()
    for item in block["items"]:
        day = item["at"].astimezone(IST).date()
        # filings are stored by symbol: shown only when this company carried the symbol on the day it was filed
        if identity.resolve(db, symbol=ref.symbol, on_date=day) != security_id:
            continue
        # from the filing's own content, so the id does not move when newer filings arrive
        content = "|".join(str(item[k]) for k in ("at", "category", "summary", "attachment_url"))
        digest = hashlib.sha256(content.encode()).hexdigest()[:12]
        source = Source(
            f"nse:announcement:{day.isoformat()}:{digest}", "NSE announcement, as the company filed it", day
        )
        text = _quote(item["summary"]) or _quote(item["category"])
        if text is None:
            continue
        if gives_advice(text):
            draft.add(source, QUOTE_WITHHELD)
        else:
            draft.add(source, f'NSE announcement filed by {ref.symbol} on {_day(day)}: "{text}".')
    draft.note = QUOTE_NOTE
    return compose("announcements", draft)


# ------------------------------------------------------------------------------------------------- matching

_PERCENT = re.compile(r"[+\-\u2212\u2013]?\d+(?:\.\d+)?\s?%")
_SYM = r"(?P<sym>[a-z0-9&-]{1,24})"
_WHEN = r"(?: (?:last night|in the last nightly run|today)| on (?P<day>\d{4}-\d{2}-\d{2}))?"
_MARKET = (
    r"what is the market mode (?:today|now|right now|last night)",
    r"what did (?:the brain|trademind) (?:say|store) about the market(?: last night| today)?",
    r"why is the market(?: mode)? (?:careful|normal|defensive|on no new trades)(?: today)?",
)
_STOCK = (
    rf"why (?:is|was) {_SYM}(?: (?:on|a|an|marked|rated))?(?: (?:trade|watch|wait|avoid|buy))?{_WHEN}",
    rf"why {_SYM}{_WHEN}",
    rf"what (?:did|does) (?:the brain|trademind) (?:say|store|think) about {_SYM}{_WHEN}",
    rf"what (?:is|was) stored (?:about|for) {_SYM}{_WHEN}",
)
_ANNOUNCEMENTS = (
    rf"what (?:has|did) {_SYM} (?:announce|announced|file|filed)(?: recently| lately)?",
    rf"(?:what are |show )?(?:the )?(?:latest |recent )?announcements? (?:for|from|by|of) {_SYM}",
)
_TERM = (
    r"(?:what does|what do) (?:the )?(?:word |term )?(?P<term>.+?) mean",
    r"(?:what is|what's|what are|define|explain|meaning of|what is meant by) (?:a |an |the )?(?P<term>.+?)",
)
_FIXED_TERMS = {
    "how long is a trade held": "horizon",
    "how long is a stock held": "horizon",
    "when is half sold": "half_out",
}
_HELP_QUESTIONS = {
    "how does the brain work": "how_the_brain_works",
    "what does the brain do": "how_the_brain_works",
    "what is practice mode": "practice_mode",
    "does the brain buy or sell by itself": "practice_mode",
    "does the brain trade by itself": "practice_mode",
}
_PART = r"what (?:does|is) (?:the )?(?P<part>.+?)(?: do)?"
_RULES_QUESTION = r"(?:what are|explain|show) (?:the )?(?:trading )?rules"


def _normalise(question: str) -> str:
    text = _PERCENT.sub("", question.replace("\u2019", "'").lower())
    return " ".join(text.split()).strip(" ?.!")


def _match(patterns: tuple[str, ...], text: str) -> re.Match[str] | None:
    return next((m for p in patterns if (m := re.fullmatch(p, text))), None)


def _template(db: Session, question: str, now: datetime) -> Reply:
    text = _normalise(question)
    if text in _HELP_QUESTIONS:
        key = _HELP_QUESTIONS[text]
        if key == "practice_mode":
            return _practice_mode(db)
        label, body = glossary.HELP[key]
        return compose("help", _help(f"help:{key}", f"How TradeMind works: {label}", body))
    if text in _FIXED_TERMS:
        return compose("term", _term(_FIXED_TERMS[text]))
    if re.fullmatch(_RULES_QUESTION, text):
        return compose("rules", _rules())
    if _match(_MARKET, text):
        return _market(db, now)
    for pattern in _TERM:
        m = re.fullmatch(pattern, text)
        if m and (key := glossary.term_key(m.group("term"))) is not None:
            return compose("term", _term(key))
    m = re.fullmatch(_PART, text)
    if m and (part := glossary.PART_ALIASES.get(m.group("part"))) is not None:
        name, does = glossary.BRAIN_PARTS[part]
        return compose(
            "help", _help(f"help:brain_part:{part}", f"How TradeMind works: {name}", f"{name}: {does}")
        )
    if m := _match(_ANNOUNCEMENTS, text):
        return _announcements(db, m.group("sym").upper(), now)
    if m := _match(_STOCK, text):
        try:
            day = date.fromisoformat(m.group("day")) if m.group("day") else None
        except ValueError:
            return _unsupported()
        return _stock(db, m.group("sym").upper(), day, now)
    return _unsupported()


# ---------------------------------------------------------------------------------------------------- ask


def ask(db: Session, question: str, *, user_id: int | str, now: datetime, limiter: lim.Limiter) -> Reply:
    """`db` should be a read-only session. Nothing from `question` is stored or logged."""

    def counted(reply: Reply, counter: str) -> Reply:
        limiter.record_refusal(counter, now)  # a number per kind per day; no text
        return reply

    if len(question) > lim.MAX_QUESTION_CHARS:
        return counted(Reply("refused", "too_long", lim.TOO_LONG), "too_long")
    code = refusal_for(question, now.astimezone(IST).date())
    if code is not None:
        return counted(_refused(code), code)
    clean = scrub(question)
    # The in-flight slot comes before the count, so a "busy" answer does not use up one of the day's questions.
    if not lim.try_enter():
        return counted(Reply("unavailable", lim.BUSY_KIND, lim.BUSY), lim.BUSY_KIND)
    try:
        admission = limiter.admit(user_id, now)
        if not admission.ok:
            capped = admission.kind in (lim.USER_CAP, lim.APP_CAP)
            reply = Reply(
                "limit" if capped else "unavailable",
                admission.kind,
                lim.DAILY_LIMIT if capped else lim.NOT_AVAILABLE,
            )
            return counted(reply, admission.kind)
        try:
            reply = _template(db, clean, now)
        except Exception as exc:  # noqa: BLE001 - only the class name: a message could hold the question or a stored value
            log.warning("assistant.answer_failed", error_kind=type(exc).__name__)
            return counted(Reply("unavailable", "failed", lim.NOT_AVAILABLE), "failed")
    finally:
        lim.leave()
    return reply if reply.status == "answered" else counted(reply, reply.kind or reply.status)
