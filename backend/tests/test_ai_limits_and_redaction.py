# ruff: noqa: E501 (long test sentences)
"""V2-M04-T05 S1: assistant limits and privacy scrubbing, against a STUB provider (fixtures P1-P7, P11-P18 of the audit).

P8-P10, P19-P21 belong to the evidence facade, the route, the switch and account deletion, which do not exist yet.
Fictional text only; no network, no paid call, no real credential."""

from __future__ import annotations

import contextlib
import threading
import time
from datetime import UTC, datetime

import pytest

from swing_trade_ml.services import ai_limits as lim
from swing_trade_ml.services import ai_pipeline as pipe
from swing_trade_ml.services.ai_redaction import scrub, states_a_position

NOW = datetime(2026, 12, 23, 6, 0, tzinfo=UTC)  # 11:30 IST


class FakeRedis:
    def __init__(self):
        self.data: dict[str, int | str] = {}
        self.ttl: dict[str, int] = {}
        self.calls = 0

    def get(self, k):
        self.calls += 1
        return self.data.get(k)

    def incr(self, k):
        return self.incrby(k, 1)

    def incrby(self, k, by):
        self.calls += 1
        self.data[k] = int(self.data.get(k, 0)) + by
        return self.data[k]

    def decr(self, k):
        self.data[k] = int(self.data.get(k, 0)) - 1
        return self.data[k]

    def expire(self, k, s):
        self.ttl[k] = s

    def set(self, k, v, ex=None):
        self.data[k] = v
        if ex:
            self.ttl[k] = ex

    def delete(self, k):
        self.data.pop(k, None)


class DeadRedis:
    def __getattr__(self, name):
        raise ConnectionError("redis is down: secret-host.internal")


@pytest.fixture()
def redis():
    return FakeRedis()


@pytest.fixture()
def limiter(redis):
    return lim.Limiter(lambda: redis)


def _ask(provider, question="What does WATCH mean?", evidence=None, user=1, limiter_=None, **kw):
    return pipe.ask(provider, question, evidence or ["Stored evidence line."], user, limiter=limiter_, now=NOW, **kw)


# ------------------------------------------------------------------------- scrubbing (P1-P5, P7)


@pytest.mark.parametrize(
    ("text", "expect", "gone"),
    [
        ("my PAN is ABCDE1234F ok", "[PAN]", ["ABCDE1234F"]),  # P1
        ("pan abcde 1234 f", "[PAN]", ["1234"]),
        ("number 4321 8765 2109 here", "[ID]", ["4321 8765 2109"]),  # P2
        ("call +91 98765 43210 or 9876543210", "[PHONE]", ["98765", "9876543210"]),  # P3
        ("a/c 123456789012 and IN30123456789012", "[ACCOUNT]", ["123456789012", "IN30123456789012"]),  # P4
        ("mail me@example.com", "[redacted]", ["me@example.com"]),  # P5
    ],
)
def test_personal_identifiers_are_replaced_by_placeholders(text, expect, gone):
    out = scrub(text)
    assert expect in out
    for g in gone:
        assert g not in out, out


def test_a_phone_number_inside_an_account_sentence_stays_a_phone_and_the_account_is_an_account():
    out = scrub("call 9876543210 about a/c 123456789012")
    assert out == "call [PHONE] about a/c [ACCOUNT]"


def test_a_long_number_without_an_account_word_is_not_called_an_account():
    assert "[ACCOUNT]" not in scrub("the order id was 123456789012345")


def test_ordinary_text_passes_unchanged():
    s = "What does WATCH mean for INFY on 16 Oct? Score 71, close 1490.50."
    assert scrub(s) == s


def test_a_secret_value_never_reaches_the_prompt(monkeypatch):  # P7 (a project secret; no provider key exists yet)
    canary = "CANARY-" + "api-key" + "-synthetic"
    monkeypatch.setenv("API_KEY", canary)
    stub = pipe.StubProvider("ok")
    _ask(stub, f"why {canary} ?", limiter_=lim.Limiter(lambda: FakeRedis()))
    assert canary not in stub.prompts[0]


def test_positive_control_the_same_text_is_visible_when_that_secret_is_not_configured(monkeypatch):
    # The canary is 24 characters, no dots or slashes: no other rule can mask it, so the test above proves the named-secret rule.
    canary = "CANARY-" + "api-key" + "-synthetic"
    assert len(canary) < 32
    monkeypatch.delenv("API_KEY", raising=False)
    stub = pipe.StubProvider("ok")
    _ask(stub, f"why {canary} ?", limiter_=lim.Limiter(lambda: FakeRedis()))
    from swing_trade_ml.core.config import settings

    if canary != str(getattr(settings, "API_KEY", "")):  # the test settings hold their own key, never this canary
        assert canary in stub.prompts[0]


@pytest.mark.parametrize(
    ("q", "yes"),
    [
        ("I hold 200 ABC at 2400, should I sell?", True),
        ("my average is 100 on XYZ", True),
        ("I bought 50 shares last week", True),
        ("What is my holding worth?", True),
        ("What does the brain hold back on a WATCH idea?", False),
        ("Why was INFY a TRADE?", False),
    ],
)
def test_a_personal_position_is_spotted_but_a_plain_question_is_not(q, yes):
    assert states_a_position(q) is yes


# ------------------------------------------------------------------------- the pipeline


def test_the_prompt_carries_placeholders_never_the_identifiers(limiter):  # P1-P4 through the whole path
    stub = pipe.StubProvider("fine")
    r = _ask(stub, "PAN ABCDE1234F, +91 98765 43210, a/c 123456789012", ["evidence ABCDE1234F"], limiter_=limiter)
    assert r.kind == "answered"
    p = stub.prompts[0]
    assert "ABCDE1234F" not in p and "98765" not in p and "123456789012" not in p
    assert "[PAN]" in p and "[PHONE]" in p and "[ACCOUNT]" in p


def test_a_position_statement_is_refused_and_the_stub_is_not_called(limiter):  # P6
    stub = pipe.StubProvider("x")
    r = _ask(stub, "I hold 200 ABC at 2400, should I sell?", limiter_=limiter)
    assert r.kind == "position" and r.text == lim.POSITION_REFUSAL and stub.prompts == []


def test_a_501_character_question_is_refused_before_anything_else(limiter, redis):  # P16
    stub = pipe.StubProvider("x")
    r = _ask(stub, "a" * 501, limiter_=limiter)
    assert r.kind == "too_long" and stub.prompts == []
    assert not any(k.startswith("ai:q:") for k in redis.data)  # not even counted


def test_advice_from_the_model_becomes_the_fixed_refusal(limiter):  # P11
    r = _ask(pipe.StubProvider("you should buy ABC, put ₹50,000 in"), limiter_=limiter)
    assert r.kind == "advice" and r.text == lim.ADVICE_REFUSAL


def test_a_failing_provider_leaves_only_a_class_name_in_the_log(limiter, capsys):  # P12
    canary = "CANARY-" + "question" + "-text"
    key = "CANARY-" + "provider" + "-key"
    stub = pipe.StubProvider(RuntimeError(f"bad request: {canary} {key}"))
    r = _ask(stub, f"tell me about {canary}", limiter_=limiter)
    assert r.kind == "failed" and r.text == lim.NOT_AVAILABLE
    seen = capsys.readouterr()
    assert canary not in seen.out + seen.err and key not in seen.out + seen.err
    assert canary not in r.text and key not in r.text


def test_the_answer_is_cut_to_3000_characters(limiter):
    r = _ask(pipe.StubProvider("word " * 2000), limiter_=limiter)
    assert len(r.text) <= lim.MAX_ANSWER_CHARS


# ------------------------------------------------------------------------- caps and fail closed (P13-P15, P17)


def test_a_counter_that_cannot_be_read_means_no_provider_call(redis):  # P13
    stub = pipe.StubProvider("x")
    r = _ask(stub, limiter_=lim.Limiter(lambda: DeadRedis()))
    assert r.kind == lim.UNAVAILABLE and r.text == lim.NOT_AVAILABLE and stub.prompts == []
    assert "secret-host" not in r.text


def test_the_21st_question_in_a_day_is_refused_and_the_count_stops_at_the_cap(limiter, redis):  # P14
    stub = pipe.StubProvider("ok")
    kinds = [_ask(stub, limiter_=limiter).kind for _ in range(21)]
    assert kinds[:20] == ["answered"] * 20 and kinds[20] == "user_cap"
    assert len(stub.prompts) == 20
    assert redis.data["ai:q:1:2026-12-23"] == 20


def test_the_day_is_an_ist_day(limiter, redis):
    stub = pipe.StubProvider("ok")
    pipe.ask(stub, "q", [], 1, limiter=limiter, now=datetime(2026, 12, 22, 19, 0, tzinfo=UTC))  # 00:30 IST on the 23rd
    assert "ai:q:1:2026-12-23" in redis.data and "ai:q:all:2026-12-23" in redis.data


def test_the_whole_app_cap_stops_another_user_too(limiter, redis):  # P15
    redis.data["ai:q:all:2026-12-23"] = lim.APP_DAILY_CAP
    stub = pipe.StubProvider("ok")
    r = _ask(stub, user=7, limiter_=limiter)
    assert r.kind == "app_cap" and stub.prompts == [] and redis.data["ai:q:7:2026-12-23"] == 0
    assert redis.data["ai:q:all:2026-12-23"] == lim.APP_DAILY_CAP


def test_counters_expire_on_their_own(limiter, redis):
    _ask(pipe.StubProvider("ok"), limiter_=limiter)
    assert redis.ttl["ai:q:1:2026-12-23"] == lim.COUNT_TTL_SECONDS
    assert redis.ttl["ai:tok:2026-12-23:in"] == lim.TOTALS_TTL_SECONDS


def test_the_prompt_never_exceeds_4000_tokens_and_drops_the_oldest_evidence(limiter):  # P17
    stub = pipe.StubProvider("ok")
    evidence = [f"old-{i} " + "word " * 800 for i in range(5)] + ["NEWEST " + "word " * 800]
    _ask(stub, "short?", evidence, limiter_=limiter)
    p = stub.prompts[0]
    assert lim.estimate_tokens(p) <= lim.MAX_INPUT_TOKENS + 5 and "NEWEST" in p and "old-0" not in p


def test_tokens_are_counted_without_any_text(limiter, redis):
    _ask(pipe.StubProvider("a short answer"), limiter_=limiter)
    assert redis.data["ai:tok:2026-12-23:in"] > 0 and redis.data["ai:tok:2026-12-23:out"] > 0
    assert all("short answer" not in str(k) + str(v) for k, v in redis.data.items())


# ------------------------------------------------------------------------- latency, retry, breaker (P18)


def test_a_timeout_is_retried_once_then_gives_the_fixed_sentence(limiter):
    stub = pipe.StubProvider(pipe.ProviderTimeout, pipe.ProviderTimeout)
    r = _ask(stub, limiter_=limiter)
    assert r.kind == "failed" and len(stub.prompts) == 2


def test_a_timeout_then_success_answers(limiter):
    stub = pipe.StubProvider(pipe.ProviderNetworkError, "second try works")
    assert _ask(stub, limiter_=limiter).text == "second try works" and len(stub.prompts) == 2


def test_another_error_is_never_retried(limiter):
    stub = pipe.StubProvider(ValueError("4xx"), "never reached")
    assert _ask(stub, limiter_=limiter).kind == "failed" and len(stub.prompts) == 1


def test_a_provider_that_never_answers_ends_inside_the_deadline_with_no_background_retry(limiter):
    release = threading.Event()
    stub = pipe.StubProvider(lambda prompt: (release.wait(5), "late")[1])
    start = time.monotonic()
    r = _ask(stub, limiter_=limiter, deadline_s=0.4)
    took = time.monotonic() - start
    release.set()
    assert r.kind == "failed" and took < 1.5  # the whole call, retry included, stays near the 0.4 s deadline
    time.sleep(0.1)
    assert len(stub.prompts) <= 2


def test_three_failures_in_a_row_open_the_breaker_for_ten_minutes(limiter, redis):
    stub = pipe.StubProvider(ValueError("boom"))
    for _ in range(3):
        assert _ask(stub, limiter_=limiter).kind == "failed"
    assert redis.data["ai:circuit"] == "1" and redis.ttl["ai:circuit"] == lim.BREAKER_SECONDS
    calls = len(stub.prompts)
    r = _ask(stub, limiter_=limiter)
    assert r.kind == "circuit" and r.text == lim.NOT_AVAILABLE and len(stub.prompts) == calls


def test_a_success_resets_the_failure_streak(limiter, redis):
    bad, good = pipe.StubProvider(ValueError("x")), pipe.StubProvider("ok")
    _ask(bad, limiter_=limiter)
    _ask(bad, limiter_=limiter)
    _ask(good, limiter_=limiter)
    _ask(bad, limiter_=limiter)
    assert "ai:circuit" not in redis.data


def test_at_most_two_questions_are_in_flight_and_the_third_is_refused_at_once(limiter):
    gate, started = threading.Event(), threading.Barrier(3, timeout=3)

    def slow(prompt):
        started.wait()
        gate.wait(3)
        return "ok"

    results = []
    threads = [threading.Thread(target=lambda n=n: results.append(_ask(pipe.StubProvider(slow), limiter_=limiter, user=n))) for n in (1, 2)]
    for t in threads:
        t.start()
    for _ in range(100):  # wait until both slots are taken
        if not lim._in_flight.acquire(blocking=False):
            break
        lim._in_flight.release()
        time.sleep(0.02)
    else:
        pytest.fail("the two questions never took both slots")
    third = _ask(pipe.StubProvider("x"), limiter_=limiter, user=3)
    assert third.kind == "busy" and third.text == lim.BUSY
    with contextlib.suppress(threading.BrokenBarrierError):
        started.wait()
    gate.set()
    for t in threads:
        t.join(5)
    assert [r.kind for r in results] == ["answered", "answered"]
    assert lim._in_flight.acquire(blocking=False)  # both slots came back
    lim._in_flight.release()


# ------------------------------------------------------------------------- shape


def test_the_limits_are_the_audited_numbers():
    assert (lim.USER_DAILY_CAP, lim.APP_DAILY_CAP, lim.MAX_IN_FLIGHT) == (20, 100, 2)
    assert (lim.MAX_QUESTION_CHARS, lim.MAX_INPUT_TOKENS, lim.MAX_OUTPUT_TOKENS, lim.MAX_ANSWER_CHARS) == (500, 4000, 600, 3000)
    assert (lim.CALL_DEADLINE_SECONDS, lim.BREAKER_FAILURES, lim.BREAKER_SECONDS) == (20.0, 3, 600)


def test_no_network_client_and_no_secret_setting_is_used_here():
    from pathlib import Path

    for mod in (lim, pipe):
        src = Path(mod.__file__).read_text(encoding="utf-8")
        for banned in ("httpx", "requests", "http_client", "urllib", "anthropic", "openai"):
            assert banned not in src, (mod.__name__, banned)
