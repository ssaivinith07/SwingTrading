"""
indicators.py — Technical indicator calculations and stock scoring engine.
Uses pandas_ta for RSI, MACD, EMA, ADX.
"""
import logging

import sys
if "numba" not in sys.modules:
    from unittest.mock import MagicMock
    sys.modules["numba"] = MagicMock()

import pandas as pd
import pandas_ta as ta

from config.settings import (
    MIN_SCORE_FOR_ENTRY, RSI_MAX, RSI_MIN,
    TRANCHE_1_PCT, TRANCHE_2_PCT, TRANCHE_3_PCT,
    VOLUME_SPIKE_RATIO,
)

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)


# ── Indicator Calculation ─────────────────────────────────────────────────────

def compute_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """
    Given a DataFrame with columns [date, open, high, low, close, volume],
    append RSI_14, MACD_12_26_9, MACDs_12_26_9, MACDh_12_26_9,
    EMA_20, EMA_50, ADX_14 columns.
    Returns the augmented DataFrame.
    """
    df = df.copy()
    df.sort_values("date", inplace=True)
    df.reset_index(drop=True, inplace=True)

    # RSI
    df.ta.rsi(length=14, append=True)          # → RSI_14

    # MACD
    df.ta.macd(fast=12, slow=26, signal=9, append=True)
    # columns: MACD_12_26_9, MACDh_12_26_9, MACDs_12_26_9

    # EMA
    df.ta.ema(length=20, append=True)           # → EMA_20
    df.ta.ema(length=50, append=True)           # → EMA_50

    # ADX
    df.ta.adx(length=14, append=True)           # → ADX_14_...
    # pandas_ta names the column ADX_14 or ADX_14_6 depending on version
    adx_col = [c for c in df.columns if c.startswith("ADX_14")]
    if adx_col:
        df.rename(columns={adx_col[0]: "ADX_14"}, inplace=True)

    return df


# ── Scoring Engine ────────────────────────────────────────────────────────────
#
# PLACEHOLDER STRATEGY — replace with your own scoring logic.
#
# The scanner/trader Lambdas only depend on this function returning an int
# 0-100 and reading the same indicator columns produced by compute_indicators()
# above (RSI_14, MACD_12_26_9, MACDs_12_26_9, MACDh_12_26_9, EMA_20, EMA_50,
# ADX_14, close, volume). Everything downstream (scanner ranking, trader entry
# gate, Telegram scan messages) just consumes the returned score — swap the
# body below for whatever weighting/rules you want.

def score_stock(df: pd.DataFrame, symbol: str) -> int:
    """
    Score a stock 0-100 from the last candle's indicator values.
    Requires df to already have indicator columns (run compute_indicators first).
    """
    required = ["RSI_14", "MACD_12_26_9", "MACDs_12_26_9", "MACDh_12_26_9",
                "EMA_20", "EMA_50", "ADX_14", "close", "volume"]
    missing = [c for c in required if c not in df.columns]
    if missing:
        logger.warning("%s: missing columns %s — score=0", symbol, missing)
        return 0

    if len(df) < 2:
        logger.warning("%s: not enough rows — score=0", symbol)
        return 0

    score = 0

    # RSI: reward being inside a neutral band (not oversold/overbought)
    rsi = df["RSI_14"].iloc[-1]
    if RSI_MIN <= rsi <= RSI_MAX:
        score += 25

    # MACD: reward histogram being positive (bullish momentum)
    hist_now = df["MACDh_12_26_9"].iloc[-1]
    if hist_now > 0:
        score += 25

    # EMA: reward price trading above both moving averages
    price = df["close"].iloc[-1]
    ema20 = df["EMA_20"].iloc[-1]
    ema50 = df["EMA_50"].iloc[-1]
    if price > ema20 > ema50:
        score += 20

    # Volume: reward a spike over the recent average
    avg_vol = df["volume"].tail(20).mean()
    last_vol = df["volume"].iloc[-1]
    if avg_vol > 0 and last_vol > avg_vol * VOLUME_SPIKE_RATIO:
        score += 20

    # ADX: reward a trending (vs. choppy) market
    adx = df["ADX_14"].iloc[-1]
    if adx > 25:
        score += 10

    logger.debug("%s score=%d (RSI=%.1f ADX=%.1f)", symbol, score, rsi, adx)
    return score


# ── Entry Condition Check ─────────────────────────────────────────────────────

def passes_entry_filter(df: pd.DataFrame, score: int) -> bool:
    """
    Final gate before placing a trade, re-checked with fresh data at execution
    time. PLACEHOLDER — tune alongside score_stock() above.
    """
    if score < MIN_SCORE_FOR_ENTRY:
        return False

    rsi   = df["RSI_14"].iloc[-1]
    price = df["close"].iloc[-1]
    ema20 = df["EMA_20"].iloc[-1]
    ema50 = df["EMA_50"].iloc[-1]
    hist  = df["MACDh_12_26_9"].iloc[-1]

    return (
        RSI_MIN <= rsi <= RSI_MAX
        and price > ema20
        and price > ema50
        and hist > 0
    )


# ── Target / SL Price Helpers ─────────────────────────────────────────────────

def calculate_targets(entry_price: float) -> dict:
    """Return tranche target prices and hard SL from an entry price."""
    from config.settings import HARD_SL_PCT
    return {
        "t1_price": round(entry_price * (1 + TRANCHE_1_PCT / 100), 2),
        "t2_price": round(entry_price * (1 + TRANCHE_2_PCT / 100), 2),
        "t3_price": round(entry_price * (1 + TRANCHE_3_PCT / 100), 2),
        "hard_sl":  round(entry_price * (1 - HARD_SL_PCT / 100), 2),
    }
