"""
breakout.py — Volume Breakout Strategy.
Looks for high-volume breakouts to new 20-day highs with high ADX trend strength.
"""
import logging
import pandas as pd
from typing import List
from shared.strategies.base import BaseStrategy

logger = logging.getLogger(__name__)

class BreakoutStrategy(BaseStrategy):
    strategy_id = "breakout"
    name = "Volume Breakout"
    description = "Captures explosive breakout moves making new 20-day highs backed by heavy volume."
    risk_pct = 2.5
    min_score_for_entry = 50

    def score_stock(self, df: pd.DataFrame, symbol: str) -> int:
        required = ["close", "high", "volume", "ADX_14", "RSI_14"]
        missing = [c for c in required if c not in df.columns]
        if missing or len(df) < 21:
            return 0

        score = 0
        price = df["close"].iloc[-1]
        prev_20_high = df["high"].iloc[-21:-1].max()

        # 20-day high breakout
        if price >= prev_20_high:
            score += 40
        elif price >= prev_20_high * 0.98:
            score += 20  # near breakout

        # Heavy volume spike (>= 2.5x 20-day avg volume)
        avg_vol = df["volume"].tail(20).mean()
        last_vol = df["volume"].iloc[-1]
        if avg_vol > 0 and last_vol >= avg_vol * 2.5:
            score += 35
        elif avg_vol > 0 and last_vol >= avg_vol * 1.8:
            score += 20

        # Strong trend (ADX > 25)
        adx = df["ADX_14"].iloc[-1]
        if adx >= 25:
            score += 25

        return score

    def passes_entry_filter(self, df: pd.DataFrame, score: int) -> bool:
        if score < self.min_score_for_entry or len(df) < 21:
            return False
        price = df["close"].iloc[-1]
        prev_20_high = df["high"].iloc[-21:-1].max()
        avg_vol = df["volume"].tail(20).mean()
        last_vol = df["volume"].iloc[-1]
        adx = df["ADX_14"].iloc[-1]

        return (
            price >= prev_20_high * 0.99
            and avg_vol > 0 and last_vol >= avg_vol * 1.8
            and adx >= 20
        )

    def get_signal_labels(self, df: pd.DataFrame) -> List[str]:
        signals = []
        if len(df) < 21:
            return signals
        last = df.iloc[-1]
        prev_20_high = df["high"].iloc[-21:-1].max()
        price = float(last["close"])
        if price >= prev_20_high:
            signals.append("High20-Break✓")
        avg_vol = df["volume"].tail(20).mean()
        last_vol = float(last["volume"])
        if avg_vol > 0 and last_vol >= avg_vol * 2.5:
            signals.append("VolBreak🚀")
        if "ADX_14" in df.columns and float(last["ADX_14"]) > 25:
            signals.append("ADX✓")
        return signals
