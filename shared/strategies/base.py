"""
base.py — Abstract Base Strategy definition for SwingBot multi-strategy engine.
"""
from abc import ABC, abstractmethod
import pandas as pd
from typing import Dict, Any, List

class BaseStrategy(ABC):
    strategy_id: str = "base"
    name: str = "Base Strategy"
    description: str = "Abstract base strategy"
    risk_pct: float = 2.0
    min_score_for_entry: int = 50

    @abstractmethod
    def score_stock(self, df: pd.DataFrame, symbol: str) -> int:
        """
        Score a stock DataFrame (with computed indicators) from 0 to 100.
        """
        pass

    @abstractmethod
    def passes_entry_filter(self, df: pd.DataFrame, score: int) -> bool:
        """
        Check if current candle satisfies final entry conditions for this strategy.
        """
        pass

    @abstractmethod
    def get_signal_labels(self, df: pd.DataFrame) -> List[str]:
        """
        Return short signal labels (e.g. ['RSI✓', 'MACD+']) for Telegram scan alerts.
        """
        pass

    def calculate_targets(self, entry_price: float) -> Dict[str, float]:
        """
        Calculate tranche targets (T1, T2, T3) and hard SL from entry price.
        Can be overridden per strategy.
        """
        from config.settings import HARD_SL_PCT, TRANCHE_1_PCT, TRANCHE_2_PCT, TRANCHE_3_PCT
        return {
            "t1_price": round(entry_price * (1 + TRANCHE_1_PCT / 100), 2),
            "t2_price": round(entry_price * (1 + TRANCHE_2_PCT / 100), 2),
            "t3_price": round(entry_price * (1 + TRANCHE_3_PCT / 100), 2),
            "hard_sl":  round(entry_price * (1 - HARD_SL_PCT / 100), 2),
        }
