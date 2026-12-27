# ruff: noqa: E501, RUF001 (the screens' own punctuation; long plain-English sentences)
"""The words the explainer defines, copied from the screens' own glossary (frontend/src/trademind/vocab.ts).

The backend cannot read the frontend at run time, so the text is repeated here; tests/test_assistant_ask.py
fails when the two differ. Every number in a definition is filled from `services/trading_rules.py`.
"""

from __future__ import annotations

from swing_trade_ml.services.trading_rules import trading_rules

# key -> (label, text). `{...}` marks a served number.
TERMS: dict[str, tuple[str, str]] = {
    "TRADE": (
        "TRADE",
        "Worth buying now, at the suggested size. It is only shown after the safety check has approved it, and it comes with a target and a stop-loss.",
    ),
    "WATCH": (
        "WATCH",
        "Looks interesting, but not a buy today — for example the safety check said no, or the market needs care. Keep an eye on it.",
    ),
    "WAIT": (
        "WAIT",
        "Nothing to do yet. The signals are weak, its sector is not among the strongest, or there is no clear set-up.",
    ),
    "AVOID": (
        "AVOID",
        "Stay away for now — for example the company's results are due soon, or the exchange has put the stock on its watch list.",
    ),
    "HOLD": (
        "HOLD",
        "Keep the stock. Nothing worrying has shown up, and its target and stop-loss still apply.",
    ),
    "MONITOR": (
        "MONITOR",
        "Keep it, but watch closely: it is not moving the way similar trades did, it is falling in a careful market, or it is doing worse than the market as a whole.",
    ),
    "REDUCE": (
        "REDUCE",
        "Sell half. The stock is up {half}% from the buy price, so half is sold to lock in that gain and the rest stays in for the +{target}% target.",
    ),
    "EXIT": ("EXIT", "Sell all of it — usually because the price has fallen to the stop-loss."),
    "market_mode": (
        "Market mode",
        "The brain's daily read of the whole market: Normal, Careful or No new trades. It decides how many new buys are allowed that day.",
    ),
    "NORMAL": ("Normal", "The market looks healthy. New ideas are allowed at full size."),
    "DEFENSIVE": ("Careful", "The market looks shaky. At most two new ideas, each at half the usual size."),
    "NO_NEW_TRADES": (
        "No new trades",
        "No new buys today — for example the market is too risky, the data is not reliable, or buying was paused. Stocks you hold are still watched and sold as usual.",
    ),
    "stop_loss": (
        "Stop-loss",
        "The price at which the stock is sold to stop the loss growing: {stop}% below the buy price. It keeps one bad trade small.",
    ),
    "target": ("Target", "The price at which the plan takes its profit: {target}% above the buy price."),
    "half_out": (
        "Sell half (first target)",
        "When a stock is up {half}%, half of it is sold to lock in some profit. The rest stays in for the +{target}% target. (The smallest accounts do not split a holding in half.)",
    ),
    "horizon": (
        "Horizon",
        "How long a trade is planned to last: at most {days} trading days, about three weeks. As a safety net, the bot sells anything still held 30 calendar days after buying it.",
    ),
    "buy_zone": (
        "Buy around",
        "The price range where buying makes sense today. Well above it, the stock has already moved and the plan no longer fits.",
    ),
    "drawdown": (
        "Drawdown",
        "How far the account has fallen from its highest value so far. If it falls {drawdown}% below that high point, new buys are paused until it recovers.",
    ),
    "sector": (
        "Sector",
        "A group of companies in the same line of business, such as banks or IT. At most 25% of the account goes into one sector; the smallest accounts hold at most one stock per sector.",
    ),
    "model_score": (
        "Model score",
        "A number from 0 to 100 that the model uses to rank stocks against each other — higher means it likes the stock more. It is a ranking, not a chance of winning.",
    ),
    "est_chance": (
        "Estimated chance",
        "How often stocks with a similar score really went up {target}% before falling {stop}%, within {days} trading days, on days the model had not seen. A guide, not a promise.",
    ),
    "paper": (
        "Paper",
        "Practice trading with pretend money. Nothing is really bought or sold, so no real money is at risk.",
    ),
    "real": ("Real", "Your actual Zerodha account: real money and real shares."),
    "unrealised": (
        "Profit / loss so far",
        "What you would gain or lose on stocks you still hold if you sold them at today's price. It only becomes real when you sell.",
    ),
    "quiet_hours": (
        "Quiet hours",
        "A time window (India time) when everyday messages wait instead of buzzing your phone. They are sent together when the window ends. Sell and safety messages still come straight away.",
    ),
    "digest": (
        "Daily digest",
        "One message a day, at the time you choose, that collects the everyday messages instead of sending each one. Sell and safety messages still come straight away.",
    ),
}

# Other ways people write a term (lower case, as the question is normalised).
ALIASES: dict[str, str] = {
    "buy": "TRADE",
    "stop": "stop_loss",
    "stop loss": "stop_loss",
    "stop-loss": "stop_loss",
    "stoploss": "stop_loss",
    "sell half": "half_out",
    "half out": "half_out",
    "first target": "half_out",
    "buy around": "buy_zone",
    "buy zone": "buy_zone",
    "drawdown limit": "drawdown",
    "sector limit": "sector",
    "model score": "model_score",
    "score": "model_score",
    "estimated chance": "est_chance",
    "paper money": "paper",
    "paper trading": "paper",
    "real money": "real",
    "unrealised": "unrealised",
    "unrealized": "unrealised",
    "profit / loss so far": "unrealised",
    "quiet hours": "quiet_hours",
    "daily digest": "digest",
    "digest": "digest",
    "market mode": "market_mode",
    "careful": "DEFENSIVE",
    "careful mode": "DEFENSIVE",
    "defensive mode": "DEFENSIVE",
    "normal mode": "NORMAL",
    "no new trades": "NO_NEW_TRADES",
}

#: Plain names of the brain's parts (vocab.ts MODULE_PLAIN, same parity test).
BRAIN_PARTS: dict[str, tuple[str, str]] = {
    "M00": ("Brain core", "Runs the steps in order and applies the safety rules."),
    "M01": ("Data check", "Checks the prices are fresh and believable before anything else uses them."),
    "M02": (
        "Price reader",
        "Turns each stock's price history into simple facts: trend, momentum, swings and volume.",
    ),
    "M03": ("Market snapshot", "Puts the market, the sectors, each stock and your account into one picture."),
    "M04": (
        "Situation spotter",
        "Names what is going on: a pullback, a breakout, a correction, a crash, or something never seen before.",
    ),
    "M05": ("Memory of similar times", "Looks up what happened after similar days in the past."),
    "M06": ("Combined opinion", "Blends all the signals into one score and checks it against past results."),
    "M07": (
        "Safety check",
        "Applies your money and risk limits. It can only say no or make a trade smaller.",
    ),
    "M08": (
        "Decision maker",
        "Turns everything into one word per stock: TRADE, WATCH, WAIT or AVOID (HOLD, MONITOR, REDUCE or EXIT for stocks you own).",
    ),
    "M09": (
        "Learning from results",
        "Scores finished ideas and suggests changes. Nothing changes until you accept.",
    ),
    "M10": (
        "Market mood",
        "Decides whether the market is normal, needs care, or is too risky for new trades.",
    ),
    "M11": (
        "Sector strength",
        "Ranks sectors against NIFTY, so stocks in stronger sectors get a small nudge.",
    ),
    "M12": ("Chart patterns", "Spots set-ups such as pullbacks and breakouts, and unusual buying."),
    "M13": ("News and events", "Watches for results dates, splits, bonuses and exchange warnings."),
    "M14": ("Portfolio balance", "Checks whether a new idea moves together with stocks you already hold."),
    "M15": ("Trade tracker", "Follows each stock you hold, day by day, against how similar trades went."),
    "M16": ("Alerts", "Sends one Telegram message a day with what needs your attention."),
    "M17": ("Brain console", "The screen that shows the brain at work."),
    "M18": ("Go-live switch", "Moves the brain from practice, to your approval, to automatic."),
}
PART_ALIASES: dict[str, str] = {
    **{name.lower(): key for key, (name, _) in BRAIN_PARTS.items()},
    "risk gate": "M07",
    "risk check": "M07",
}

#: The plain-English "how it works" pages (the first-time tour, Tour.tsx).
HELP: dict[str, tuple[str, str]] = {
    "how_the_brain_works": (
        "How the brain works",
        "Once a day, after the market closes, the brain reads the market, ranks stocks and runs a safety check. The safety check can only say no or make a trade smaller.",
    ),
    "practice_mode": (
        "Practice mode",
        "It is in practice mode: its ideas are recorded and scored, and it does not buy or sell anything by itself. Moving it on from practice is the owner’s decision; nothing switches it on by itself.",
    ),
}


#: How the screens word a stored evidence status (intelLabels.ts EVIDENCE_TEXT, parity test).
EVIDENCE_TEXT: dict[str, str] = {
    "missing": "No proof on record",
    "insufficient": "Too little history to judge",
    "unvalidated": "Tested, not proven",
    "available": "Measured on past data",
}


def _percent(fraction: float) -> str:
    return f"{round(fraction * 100, 2):g}"


def numbers() -> dict[str, str]:
    """The served numbers the definitions quote."""
    rules = trading_rules()
    plan = rules["brain_plan"]
    return {
        "target": _percent(plan["target_pct"]),
        "stop": _percent(plan["stop_pct"]),
        "half": _percent(plan["half_out_pct"]),
        "days": str(plan["max_sessions"]),
        "drawdown": _percent(rules["risk_limits"]["max_drawdown_pct"]),
    }


def term_text(key: str) -> str:
    return TERMS[key][1].format(**numbers())


def term_key(phrase: str) -> str | None:
    """The glossary key a phrase names, or None."""
    if phrase in ALIASES:
        return ALIASES[phrase]
    for key, (label, _) in TERMS.items():
        if phrase in (key.lower(), label.lower()):
            return key
    return None
