# ruff: noqa: E501  (one plain-English line per input reads best unwrapped)
"""Plain-English descriptions of the inputs a stored model reads (V2-M03-T04, slice S-C).

Read-only static text. It never imports or changes ml/features.py (frozen); it only matches the input
names a model row stores in `ml_models.feature_names`. An input with no entry here is shown as
"No description yet", never guessed.

Wording rules: plain English for a reader who is not a trader or an ML expert; say what is measured, not what it
means for the future. "Ratio" style inputs compare the latest close with an average of past closes.
"""

from __future__ import annotations

from typing import Any

NO_DESCRIPTION = "No description yet"

DESCRIPTIONS: dict[str, str] = {
    # trend
    "sma_10_ratio": "How far today's price is above or below its average over the last 10 trading days.",
    "sma_20_ratio": "How far today's price is above or below its average over the last 20 trading days.",
    "sma_50_ratio": "How far today's price is above or below its average over the last 50 trading days.",
    "sma_200_ratio": "How far today's price is above or below its average over the last 200 trading days.",
    "ema_12_ratio": "How far today's price is above or below a 12-day average that counts recent days more.",
    "ema_26_ratio": "How far today's price is above or below a 26-day average that counts recent days more.",
    "sma_10_50_cross": "How far the 10-day average price is above or below the 50-day average price.",
    "sma_50_200_cross": "How far the 50-day average price is above or below the 200-day average price.",
    # momentum
    "rsi_14": "A 0 to 100 score over the last 14 days. Higher means the rises were bigger than the falls; lower means the falls were bigger.",
    "macd": "The gap between a 12-day and a 26-day average price, shown as a share of the price.",
    "macd_signal": "A 9-day smoothed version of the 12-day versus 26-day gap, shown as a share of the price.",
    "macd_hist": "The difference between the 12-vs-26-day gap and its 9-day smoothed version, as a share of the price.",
    "stoch_k": "Where today's close sits between the lowest and highest price of the last 14 days, from 0 to 100.",
    "stoch_d": "A 3-day average of the previous measure (where the close sits in the last 14 days' range).",
    "williams_r": "Where today's close sits in the last 14 days' range, from -100 (at the low) to 0 (at the high).",
    "roc_10": "How much the price has changed over the last 10 trading days, as a share.",
    "roc_20": "How much the price has changed over the last 20 trading days, as a share.",
    # volatility
    "atr_14_pct": "The average size of the daily price swing over 14 days, counting any gap from the previous close, as a share of the price.",
    "bb_position": "Where today's price sits within a band drawn two normal swings either side of its 20-day average.",
    "bb_width": "How wide that 20-day band is compared with the 20-day average price. A wide band means bigger swings.",
    "volatility_20": "How much the daily price change has varied over the last 20 days, scaled to a yearly figure.",
    # volume
    "volume_ratio_20": "Today's number of shares traded compared with the average of the last 20 days.",
    "obv_slope": "The change in a running total of volume (added on up days, removed on down days) over 10 days, divided by the average daily volume of the last 20 days.",
    "mfi_14": "A 0 to 100 score like the 14-day up-day score, but weighted by the money traded each day.",
    "cmf_20": "Over 20 days, whether closes landed nearer the day's high or low, weighted by volume. Runs from -1 to 1.",
    # price structure
    "return_1d": "How much the price changed since the previous trading day, as a share.",
    "return_5d": "How much the price changed over the last 5 trading days, as a share.",
    "return_10d": "How much the price changed over the last 10 trading days, as a share.",
    "return_20d": "How much the price changed over the last 20 trading days, as a share.",
    "high_20_dist": "How far today's price is below the highest price of the last 20 days. Zero means at that high.",
    "low_20_dist": "How far today's price is above the lowest price of the last 20 days. Zero means at that low.",
    "high_52w_dist": "How far today's price is below the highest price of the last year. Zero means at that high.",
    "gap_pct": "How far today's opening price was above or below yesterday's close, as a share.",
    "body_pct": "How much of today's high-to-low range is the gap between the open and the close.",
    "upper_wick_pct": "How much of today's high-to-low range sits above both the open and the close.",
    "lower_wick_pct": "How much of today's high-to-low range sits below both the open and the close.",
    "days_since_52w_high": "How many trading days ago the highest price of the last year was reached.",
    "days_since_52w_low": "How many trading days ago the lowest price of the last year was reached.",
    "streak": "How many days in a row the price has closed up (positive) or closed down (negative).",
    # regime
    "adx_14": "A 0 to 100 score of how strong the current price trend is over 14 days, in either direction.",
    "trend_strength": "The trend-strength score, given a plus sign if the 10-day average is above the 50-day, else a minus.",
    "volatility_percentile_rank": "Where today's 20-day price variation ranks within the last year, from 0 (lowest) to 1 (highest).",
    # market context
    "relative_strength_5d": "The stock's 5-day price change minus the Nifty index's 5-day change.",
    "relative_strength_20d": "The stock's 20-day price change minus the Nifty index's 20-day change.",
    "nifty_volatility_20": "How much the Nifty index's daily change has varied over 20 days, scaled to a yearly figure.",
    "nifty_trend_regime": "Whether the Nifty's 50-day average is above (1) or below (-1) its 200-day average. It is 0 when there is not enough history to tell.",
    # sector context
    "sector_relative_strength_5d": "The stock's 5-day price change minus the change of its own sector index.",
    "sector_relative_strength_20d": "The stock's 20-day price change minus the change of its own sector index.",
    "sector_trend_regime": "Whether the stock's sector index 50-day average is above (1) or below (-1) its 200-day average. It is 0 when there is not enough history to tell.",
    # macro and breadth
    "vix_change_5d": "How much India VIX, the market's fear gauge, changed over the last 5 trading days, as a share of its earlier level.",
    "vix_percentile_rank": "Where today's India VIX ranks within the last year, from 0 (lowest) to 1 (highest).",
    "breadth_pct_above_sma50": "The share of watchlist stocks trading above their own 50-day average price.",
    "breadth_advance_pct": "The share of watchlist stocks whose price rose that day.",
    # sector research set (ml/sector_features.py)
    "sector_ret_10d_vs_nifty": "The stock's sector index 10-day price change minus the Nifty index's 10-day change.",
    "sector_ret_20d_vs_nifty": "The stock's sector index 20-day price change minus the Nifty index's 20-day change.",
    "sector_rank_10d": "Where the stock's sector ranks among sectors on 10-day price change, from 0 (weakest) to 1 (strongest).",
    "stock_vs_sector_10d": "The stock's 10-day price change minus its own sector index's 10-day change.",
}  # fmt: skip


def describe_feature(name: Any) -> str | None:
    """The plain-English line for one stored input name, or None when there is none (never guessed)."""
    return DESCRIPTIONS.get(name) if isinstance(name, str) else None


def describe_inputs(names: Any) -> list[dict[str, Any]]:
    """One row per distinct stored input, in stored order: name, description ("No description yet" when unknown),
    described (True when the glossary has a line). A non-list, or non-text items, give nothing for those items."""
    if not isinstance(names, (list, tuple)):
        return []
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for name in names:
        if not isinstance(name, str) or name in seen:
            continue
        seen.add(name)
        text = DESCRIPTIONS.get(name)
        out.append({"name": name, "description": text or NO_DESCRIPTION, "described": text is not None})
    return out
