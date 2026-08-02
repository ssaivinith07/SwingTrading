"""
mean_reversion.py — Mean Reversion / Dip Buyer Strategy.
Looks for stocks bouncing from pullbacks (RSI oversold rebound < 45, support near EMA50, turning MACD histogram).
"""
import logging
import pandas as pd
from typing import List
from shared.strategies.base import BaseStrategy

logger = logging.getLogger(__name__)

class MeanReversionStrategy(BaseStrategy):
    strategy_id = "mean_reversion"
    name = "Mean Reversion (Dip Buyer)"
    description = "Picks up temporary dips in uptrending stocks as RSI bounces from oversold levels."
    risk_pct = 1.5
    min_score_for_entry = 45

    def score_stock(self, df: pd.DataFrame, symbol: str) -> int:
        required = ["RSI_14", "MACDh_12_26_9", "EMA_50", "close", "volume"]
        missing = [c for c in required if c not in df.columns]
        if missing or len(df) < 3:
            return 0

        score = 0
        rsi_now = df["RSI_14"].iloc[-1]
        rsi_prev = df["RSI_14"].iloc[-2]

        # Reward low/oversold RSI bouncing upward
        if 25 <= rsi_now <= 45:
            score += 30
            if rsi_now > rsi_prev:
                score += 15  # RSI turning up

        # Price close to EMA50 support (within 3%)
        price = df["close"].iloc[-1]
        ema50 = df["EMA_50"].iloc[-1]
        if ema50 > 0:
            diff_pct = abs(price - ema50) / ema50 * 100
            if diff_pct <= 3.0:
                score += 30

        # MACD histogram turning upward
        hist_now = df["MACDh_12_26_9"].iloc[-1]
        hist_prev = df["MACDh_12_26_9"].iloc[-2]
        if hist_now > hist_prev:
            score += 25

        return score

    def passes_entry_filter(self, df: pd.DataFrame, score: int) -> bool:
        if score < self.min_score_for_entry:
            return False
        rsi = df["RSI_14"].iloc[-1]
        price = df["close"].iloc[-1]
        ema50 = df["EMA_50"].iloc[-1]
        hist_now = df["MACDh_12_26_9"].iloc[-1]
        hist_prev = df["MACDh_12_26_9"].iloc[-2]

        return (
            25 <= rsi <= 50
            and price >= ema50 * 0.97
            and hist_now > hist_prev
        )

    def get_signal_labels(self, df: pd.DataFrame) -> List[str]:
        signals = []
        last = df.iloc[-1]
        prev = df.iloc[-2] if len(df) > 1 else df.iloc[-1]
        if "RSI_14" in df.columns:
            rsi = float(last["RSI_14"])
            if 25 <= rsi <= 45:
                signals.append("DipRSI✓")
        if "EMA_50" in df.columns:
            price = float(last["close"])
            ema50 = float(last["EMA_50"])
            if ema50 > 0 and abs(price - ema50) / ema50 * 100 <= 3.0:
                signals.append("EMA50-Support✓")
        if "MACDh_12_26_9" in df.columns:
            if float(last["MACDh_12_26_9"]) > float(prev["MACDh_12_26_9"]):
                signals.append("MACD-Turn↑")
        return signals
