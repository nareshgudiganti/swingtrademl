# ruff: noqa: E501, N818 (long explanatory lines; ProviderTimeout reads better without an Error suffix)
"""One question, start to finish, against a STUB provider only (V2-M04-T05 S1; audit sections 3 and 4a).

Order: too long -> position statement -> scrub -> daily and app caps (fail closed) -> breaker -> in-flight slot -> trim the
prompt -> one call with a 20 s total deadline and at most one retry (timeout or network error only) -> answer check ->
count tokens. Every refusal and failure becomes a fixed sentence; no question, answer or error text is logged or stored.

No network client exists in this module and no endpoint calls `ask` (the explainer route answers from templates and
shares only the limits, the scrubber and `gives_advice`). A real provider is added only after the provider-terms
checklist (audit section 5) is filled in and approved by the owner.
"""

from __future__ import annotations

import concurrent.futures
import re
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from swing_trade_ml.core.logging import get_logger
from swing_trade_ml.services import ai_limits as lim
from swing_trade_ml.services.ai_redaction import scrub, states_a_position

log = get_logger(__name__)


class ProviderTimeout(Exception):
    """The provider did not answer in time (retryable once)."""


class ProviderNetworkError(Exception):
    """A network-level failure (retryable once)."""


class Provider(Protocol):
    def complete(self, prompt: str, max_tokens: int, timeout_s: float) -> str: ...


class StubProvider:
    """The only provider that exists. Answers from a script: a string, or an exception class/instance to raise.
    Records every prompt it receives so a test can prove what would have left the server."""

    def __init__(self, *script):
        self.script = list(script) or ["A fixed stub answer."]
        self.prompts: list[str] = []

    def complete(self, prompt: str, max_tokens: int, timeout_s: float) -> str:
        self.prompts.append(prompt)
        step = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        if isinstance(step, BaseException) or (isinstance(step, type) and issubclass(step, BaseException)):
            raise step if isinstance(step, BaseException) else step()
        if callable(step):
            return step(prompt)
        return str(step)


@dataclass(frozen=True)
class Reply:
    text: str
    kind: str  # "answered", or the reason it was not: too_long, position, user_cap, app_cap, unavailable, circuit, busy, failed, advice
    tokens_in: int = 0
    tokens_out: int = 0


_MODAL = r"(?:should|must|ought\s+to|need\s+to|(?:are|is)\s+(?:advised|urged|recommended)\s+to)"
_ADVERB = r"(?:(?:now|immediately|also|consider)\s+)?"
_ADVICE = re.compile(
    rf"\byou\s+{_MODAL}\s+{_ADVERB}(?:buy|sell|hold|invest|short|put|accumulate)\b"
    # the same said about other people: "investors should buy", "traders are advised to sell"
    rf"|\b(?:investors?|traders?|readers?|clients|everyone|anyone|the\s+public)\s+{_MODAL}\s+{_ADVERB}"
    r"(?:buy|sell|accumulate|short|exit|book\s+profits?|invest\s+in\s+(?:this|the)\s+(?:stock|shares?|scrip|company)"
    r"|hold\s+(?:on\s+to\s+)?(?:this|the)\s+(?:stock|scrip|counter))\b"
    # shareholders are spoken to by ordinary filings (buyback, offer, demat), so only a plain call counts
    rf"|\bshareholders\s+{_MODAL}\s+{_ADVERB}(?:accumulate|(?:buy|sell)\s+(?:more\s+)?(?:now|immediately|this\s+stock))\b"
    r"|\b(?:advise[sd]?|urge[sd]?|recommend(?:s|ed)?)\s+(?:you|investors|traders)\s+to\s+(?:buy|sell|accumulate)\b"
    r"|\b(?:buy|sell)\s+(?:now|it|this|these)\b"
    # "offer to buy shares", "the company will sell shares" report a company's own act and are not a call
    r"|(?<!\bto )(?<!\bwill )(?<!\bshall )(?<!\bmay )(?<!\bnot )\b(?:buy|sell)\s+shares?\b"
    r"|\b(?:put|invest)\s+(?:₹|rs\.?|inr)\s?[\d,]+",
    re.I,
)


def gives_advice(text: str) -> bool:
    """Does the text tell someone what to buy, sell or put money in?"""
    return bool(_ADVICE.search(text or ""))


def _call(provider: Provider, prompt: str, deadline_s: float) -> str:
    """One call, then at most one retry for a timeout or network error, never past `deadline_s` in total."""
    start = time.monotonic()
    for attempt in (1, 2):
        left = deadline_s - (time.monotonic() - start)
        if left <= 0:
            raise ProviderTimeout
        pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        future = pool.submit(provider.complete, prompt, lim.MAX_OUTPUT_TOKENS, left)
        try:
            return future.result(timeout=left)
        except concurrent.futures.TimeoutError:
            error: Exception = ProviderTimeout()
        except (ProviderTimeout, ProviderNetworkError) as exc:
            error = exc
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
        if attempt == 2:
            raise error
    raise ProviderTimeout  # unreachable


def ask(
    provider: Provider,
    question: str,
    evidence: list[str],
    user_id: int | str,
    *,
    limiter: lim.Limiter | None = None,
    now: datetime | None = None,
    deadline_s: float = lim.CALL_DEADLINE_SECONDS,
) -> Reply:
    limiter = limiter or lim.Limiter()
    now = now or datetime.now(UTC)

    def refuse(kind: str, text: str) -> Reply:
        limiter.record_refusal(kind, now)
        return Reply(text, kind)

    if len(question) > lim.MAX_QUESTION_CHARS:
        return refuse("too_long", lim.TOO_LONG)  # before anything is scrubbed, counted or sent
    if states_a_position(question):
        return refuse("position", lim.POSITION_REFUSAL)

    clean_question = scrub(question)
    adm = limiter.admit(user_id, now)
    if not adm.ok:
        text = {lim.USER_CAP: lim.DAILY_LIMIT, lim.APP_CAP: lim.DAILY_LIMIT}.get(adm.kind, lim.NOT_AVAILABLE)
        return refuse(adm.kind, text)
    if not lim.try_enter():
        return refuse(lim.BUSY_KIND, lim.BUSY)
    try:
        kept = lim.fit_to_tokens([scrub(e) for e in evidence], clean_question)
        prompt = "\n".join([*kept, "Question: " + clean_question])
        tokens_in = lim.estimate_tokens(prompt)
        try:
            raw = _call(provider, prompt, deadline_s)
        except Exception as exc:  # noqa: BLE001 - only the class name is kept; the message may hold the question or a key
            opened = limiter.record_failure()
            log.warning("ai_pipeline.call_failed", error_kind=type(exc).__name__, breaker_opened=opened)
            limiter.record_refusal("failed", now)
            return Reply(lim.NOT_AVAILABLE, "failed", tokens_in)
        limiter.record_success()
        answer = scrub(raw)[: lim.MAX_ANSWER_CHARS]
        tokens_out = lim.estimate_tokens(answer)
        limiter.record_tokens(tokens_in, tokens_out, now)
        if _ADVICE.search(answer):
            limiter.record_refusal("advice", now)
            return Reply(lim.ADVICE_REFUSAL, "advice", tokens_in, tokens_out)
        return Reply(answer, "answered", tokens_in, tokens_out)
    finally:
        lim.leave()
