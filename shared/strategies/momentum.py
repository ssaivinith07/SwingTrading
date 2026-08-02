"""
momentum.py — Swing Momentum Strategy.
Trend alignment (Price > EMA20 > EMA50), positive MACD histogram, RSI in neutral band (30-70), volume spike.
"""
import logging
import pandas as pd
from typing import List
from shared.strategies.base import BaseStrategy
from config.settings import RSI_MIN, RSI_MAX, VOLUME_SPIKE_RATIO, MIN_SCORE_FOR_ENTRY

logger = logging.getLogger(__name__)

class MomentumStrategy(BaseStrategy):
    strategy_id = "momentum"
    name = "Swing Momentum"
    description = "Trend-following strategy looking for moving average alignment, MACD momentum, and volume expansion."
    risk_pct = 2.0
    min_score_for_entry = MIN_SCORE_FOR_ENTRY

    def score_stock(self, df: pd.DataFrame, symbol: str) -> int:
        required = ["RSI_14", "MACD_12_26_9", "MACDs_12_26_9", "MACDh_12_26_9",
                    "EMA_20", "EMA_50", "ADX_14", "close", "volume"]
        missing = [c for c in required if c not in df.columns]
        if missing or len(df) < 2:
            return 0

        score = 0
        rsi = df["RSI_14"].iloc[-1]
        if RSI_MIN <= rsi <= RSI_MAX:
            score += 25

        hist_now = df["MACDh_12_26_9"].iloc[-1]
        if hist_now > 0:
            score += 25

        price = df["close"].iloc[-1]
        ema20 = df["EMA_20"].iloc[-1]
        ema50 = df["EMA_50"].iloc[-1]
        if price > ema20 > ema50:
            score += 20

        avg_vol = df["volume"].tail(20).mean()
        last_vol = df["volume"].iloc[-1]
        if avg_vol > 0 and last_vol > avg_vol * VOLUME_SPIKE_RATIO:
            score += 20

        adx = df["ADX_14"].iloc[-1]
        if adx > 25:
            score += 10

        return score

    def passes_entry_filter(self, df: pd.DataFrame, score: int) -> bool:
        if score < self.min_score_for_entry:
            return False
        rsi = df["RSI_14"].iloc[-1]
        price = df["close"].iloc[-1]
        ema20 = df["EMA_20"].iloc[-1]
        ema50 = df["EMA_50"].iloc[-1]
        hist = df["MACDh_12_26_9"].iloc[-1]

        return (
            RSI_MIN <= rsi <= RSI_MAX
            and price > ema20 > ema50
            and hist > 0
        )

    def get_signal_labels(self, df: pd.DataFrame) -> List[str]:
        signals = []
        last = df.iloc[-1]
        prev = df.iloc[-2] if len(df) > 1 else df.iloc[-1]
        if "RSI_14" in df.columns:
            rsi = float(last["RSI_14"])
            if RSI_MIN <= rsi <= RSI_MAX:
                signals.append("RSI✓")
        if "MACD_12_26_9" in df.columns and "MACDs_12_26_9" in df.columns:
            if float(last["MACD_12_26_9"]) > float(last["MACDs_12_26_9"]) and \
               float(prev["MACD_12_26_9"]) <= float(prev["MACDs_12_26_9"]):
                signals.append("MACD✗")
            elif float(last["MACDh_12_26_9"]) > 0:
                signals.append("MACD+")
        if "EMA_20" in df.columns and "EMA_50" in df.columns:
            if float(last["close"]) > float(last["EMA_20"]) > float(last["EMA_50"]):
                signals.append("EMA✓")
        if "ADX_14" in df.columns and float(last["ADX_14"]) > 25:
            signals.append("ADX✓")
        avg_vol = df["volume"].tail(20).mean()
        if avg_vol > 0 and float(last["volume"]) > avg_vol * VOLUME_SPIKE_RATIO:
            signals.append("VOL✓")
        return signals
