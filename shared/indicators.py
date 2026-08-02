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

# ── Multi-Strategy Delegation Helpers ─────────────────────────────────────────

def score_stock(df: pd.DataFrame, symbol: str, strategy_id: str = "momentum") -> int:
    """Score a stock using the specified strategy_id (defaults to 'momentum')."""
    from shared.strategies.registry import get_strategy
    strat = get_strategy(strategy_id)
    return strat.score_stock(df, symbol) if strat else 0


def passes_entry_filter(df: pd.DataFrame, score: int, strategy_id: str = "momentum") -> bool:
    """Check entry condition filter for the specified strategy_id."""
    from shared.strategies.registry import get_strategy
    strat = get_strategy(strategy_id)
    return strat.passes_entry_filter(df, score) if strat else False


def calculate_targets(entry_price: float, strategy_id: str = "momentum") -> dict:
    """Return tranche target prices and hard SL from entry price using strategy_id rules."""
    from shared.strategies.registry import get_strategy
    strat = get_strategy(strategy_id)
    if strat:
        return strat.calculate_targets(entry_price)
    from config.settings import HARD_SL_PCT, TRANCHE_1_PCT, TRANCHE_2_PCT, TRANCHE_3_PCT
    return {
        "t1_price": round(entry_price * (1 + TRANCHE_1_PCT / 100), 2),
        "t2_price": round(entry_price * (1 + TRANCHE_2_PCT / 100), 2),
        "t3_price": round(entry_price * (1 + TRANCHE_3_PCT / 100), 2),
        "hard_sl":  round(entry_price * (1 - HARD_SL_PCT / 100), 2),
    }

