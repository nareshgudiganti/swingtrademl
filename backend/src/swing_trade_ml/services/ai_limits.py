# ruff: noqa: E501 (long explanatory lines)
"""Cost, size and load limits for a future assistant (V2-M04-T05 S1, audit section 3). No provider is called here.

Counters live in Redis (already running with persistence), with no migration. Every limit FAILS CLOSED: if a counter cannot
be read or written, the question is refused, unlike the per-IP sign-in limiter (`api/rate_limit.py`) which fails open.

  per user per day   20            whole app per day   100           in flight   2 (this process)
  question           500 characters      prompt   4,000 tokens       answer   600 tokens, 3,000 characters
  one call           20 s in total, one retry (timeout or network error only); 3 failures in a row open a 10-minute breaker

Counts and tokens are exact; money is not stored here (the provider-side spending cap is the backstop, audit 3d). Tokens are
estimated at 4 characters each until a provider and its tokenizer are chosen.
"""

from __future__ import annotations

import contextlib
import math
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal
from zoneinfo import ZoneInfo

from swing_trade_ml.core.config import settings
from swing_trade_ml.core.logging import get_logger

log = get_logger(__name__)

IST = ZoneInfo("Asia/Kolkata")

USER_DAILY_CAP = 20
APP_DAILY_CAP = 100
MAX_IN_FLIGHT = 2
MAX_QUESTION_CHARS = 500
MAX_INPUT_TOKENS = 4000
MAX_OUTPUT_TOKENS = 600
MAX_ANSWER_CHARS = 3000
CALL_DEADLINE_SECONDS = 20.0
CONNECT_SECONDS = 5.0
BREAKER_FAILURES = 3
BREAKER_SECONDS = 600
COUNT_TTL_SECONDS = 2 * 24 * 3600
TOTALS_TTL_SECONDS = 40 * 24 * 3600
REDIS_TIMEOUT_SECONDS = 0.5

# Fixed sentences: nothing from a question, an answer or an error ever goes into them.
NOT_AVAILABLE = "The explainer is not available right now. Everything else in TradeMind works as usual."
BUSY = "The explainer is busy. Please try again in a moment."
DAILY_LIMIT = "The daily limit for the explainer has been reached. It resets tomorrow."
TOO_LONG = f"Please keep the question under {MAX_QUESTION_CHARS} characters."
POSITION_REFUSAL = "The explainer cannot comment on your own holdings. Ask about a stock or about how TradeMind works."
ADVICE_REFUSAL = "The explainer explains what TradeMind found. It does not tell anyone what to buy or sell."

# Why a question was not sent; each is a counter name, never free text.
OK, UNAVAILABLE, CIRCUIT, USER_CAP, APP_CAP, BUSY_KIND = "ok", "unavailable", "circuit", "user_cap", "app_cap", "busy"

_in_flight = threading.BoundedSemaphore(MAX_IN_FLIGHT)


def estimate_tokens(text: str) -> int:
    """About 4 characters a token (a placeholder until a provider's tokenizer is chosen). Never zero for non-empty text."""
    return math.ceil(len(text) / 4) if text else 0


def fit_to_tokens(evidence: list[str], question: str, max_tokens: int = MAX_INPUT_TOKENS) -> list[str]:
    """Evidence pieces (oldest first) trimmed from the front until question plus evidence fits `max_tokens`."""
    room = max_tokens - estimate_tokens(question)
    kept: list[str] = []
    for piece in reversed(evidence):
        cost = estimate_tokens(piece)
        if cost > room:
            break
        kept.append(piece)
        room -= cost
    return list(reversed(kept))


def _redis():
    import redis

    return redis.Redis.from_url(
        settings.REDIS_URL, socket_timeout=REDIS_TIMEOUT_SECONDS, socket_connect_timeout=REDIS_TIMEOUT_SECONDS
    )


def _day(now: datetime) -> str:
    return now.astimezone(IST).date().isoformat()


@dataclass(frozen=True)
class Admission:
    ok: bool
    kind: str  # one of the kind names above


class Limiter:
    """Redis counters and the breaker. `client_factory` is swapped in tests; production uses the project's Redis."""

    def __init__(self, client_factory: Callable[[], Any] | None = None):
        self._factory = client_factory or _redis

    # ----------------------------------------------------------------- admit

    def admit(self, user_id: int | str, now: datetime | None = None) -> Admission:
        """May one more question be sent? Counts it when yes. Any Redis trouble is a refusal (fail closed)."""
        now = now or datetime.now(UTC)
        day = _day(now)
        try:
            r = self._factory()
            if r.get("ai:circuit"):
                return Admission(False, CIRCUIT)
            user_key, app_key = f"ai:q:{user_id}:{day}", f"ai:q:all:{day}"
            # The expiry is set on every count, not only the first, so one that was lost is repaired by the next
            # question. A count over the cap is taken back BEFORE that call, so its failure cannot leave it there.
            if r.incr(user_key) > USER_DAILY_CAP:
                r.decr(user_key)
                r.expire(user_key, COUNT_TTL_SECONDS)
                return Admission(False, USER_CAP)
            r.expire(user_key, COUNT_TTL_SECONDS)
            if r.incr(app_key) > APP_DAILY_CAP:
                r.decr(app_key)
                r.decr(user_key)
                r.expire(app_key, COUNT_TTL_SECONDS)
                return Admission(False, APP_CAP)
            r.expire(app_key, COUNT_TTL_SECONDS)
            return Admission(True, OK)
        except Exception as exc:  # noqa: BLE001 - the error text is never logged; a counter we cannot read means no question
            log.warning("ai_limits.counter_unavailable", error_kind=type(exc).__name__)
            return Admission(False, UNAVAILABLE)

    # ------------------------------------------------------------ recording

    def _bump(self, key: str, by: int, ttl: int) -> None:
        r = self._factory()
        r.incrby(key, by)
        r.expire(key, ttl)  # every time: an expiry lost once is set by the next write

    def record_tokens(self, tokens_in: int, tokens_out: int, now: datetime | None = None) -> None:
        day = _day(now or datetime.now(UTC))
        try:
            self._bump(f"ai:tok:{day}:in", int(tokens_in), TOTALS_TTL_SECONDS)
            self._bump(f"ai:tok:{day}:out", int(tokens_out), TOTALS_TTL_SECONDS)
        except Exception as exc:  # noqa: BLE001
            log.warning("ai_limits.record_failed", error_kind=type(exc).__name__)

    def record_refusal(self, kind: str, now: datetime | None = None) -> None:
        day = _day(now or datetime.now(UTC))
        try:
            self._bump(f"ai:ref:{day}:{kind}", 1, TOTALS_TTL_SECONDS)
        except Exception as exc:  # noqa: BLE001
            log.warning("ai_limits.record_failed", error_kind=type(exc).__name__)

    def record_feedback(self, verdict: Literal["helpful", "not_helpful"], now: datetime | None = None) -> bool:
        """One more "helpful" or "not helpful" for the day: a number, with no person, question or answer.
        False when it could not be counted, so the screen never claims it was."""
        day = _day(now or datetime.now(UTC))
        try:
            self._bump(f"ai:fb:{day}:{verdict}", 1, TOTALS_TTL_SECONDS)
            return True
        except Exception as exc:  # noqa: BLE001
            log.warning("ai_limits.record_failed", error_kind=type(exc).__name__)
            return False

    def record_success(self) -> None:
        try:
            self._factory().delete("ai:fails")
        except Exception as exc:  # noqa: BLE001
            log.warning("ai_limits.record_failed", error_kind=type(exc).__name__)

    def record_failure(self) -> bool:
        """One failed call. The third in a row opens the breaker for 10 minutes; True when it just opened."""
        try:
            r = self._factory()
            n = r.incr("ai:fails")
            r.expire("ai:fails", BREAKER_SECONDS)  # every failure, so a lost expiry is repaired
            if n >= BREAKER_FAILURES:
                r.set("ai:circuit", "1", ex=BREAKER_SECONDS)
                r.delete("ai:fails")
                return True
        except Exception as exc:  # noqa: BLE001
            log.warning("ai_limits.record_failed", error_kind=type(exc).__name__)
        return False


def try_enter() -> bool:
    """One of the 2 in-flight slots, without waiting. False means busy: refuse at once."""
    return _in_flight.acquire(blocking=False)


def leave() -> None:
    with contextlib.suppress(ValueError):  # released more often than entered: ignore
        _in_flight.release()
