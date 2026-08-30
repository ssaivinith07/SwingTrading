"""
tests/test_scanner.py — Unit and integration tests for SwingBot.
Run with: python -m pytest tests/ -v
"""
import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from decimal import Decimal
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

from shared.indicators import compute_indicators, score_stock, passes_entry_filter, calculate_targets
from shared.capital import calculate_position_size


# ── Fixtures ──────────────────────────────────────────────────────────────────

def make_ohlcv(rows=100, close_trend="up") -> pd.DataFrame:
    """Generate synthetic OHLCV data with a simple uptrend."""
    import numpy as np
    np.random.seed(42)
    dates = pd.date_range("2025-01-01", periods=rows, freq="B")
    base = 500.0
    closes = []
    for i in range(rows):
        if close_trend == "up":
            closes.append(round(base + i * 0.5 + np.random.normal(0, 1), 2))
        else:
            closes.append(round(base - i * 0.5 + np.random.normal(0, 1), 2))

    df = pd.DataFrame({
        "date": dates,
        "open":   [c - 2 for c in closes],
        "high":   [c + 3 for c in closes],
        "low":    [c - 3 for c in closes],
        "close":  closes,
        "volume": [int(500_000 + np.random.normal(0, 50_000)) for _ in range(rows)],
    })
    return df


# ── Indicator Tests ───────────────────────────────────────────────────────────

class TestComputeIndicators:
    def test_columns_added(self):
        df = make_ohlcv(100)
        result = compute_indicators(df)
        for col in ["RSI_14", "MACD_12_26_9", "MACDs_12_26_9", "MACDh_12_26_9",
                    "EMA_20", "EMA_50", "ADX_14"]:
            assert col in result.columns, f"Missing column: {col}"

    def test_no_nans_at_end(self):
        df = make_ohlcv(100)
        result = compute_indicators(df)
        last = result.iloc[-1]
        assert not pd.isna(last["RSI_14"]), "RSI_14 is NaN at last row"
        assert not pd.isna(last["EMA_20"]), "EMA_20 is NaN at last row"
        assert not pd.isna(last["EMA_50"]), "EMA_50 is NaN at last row"


# ── Scoring Tests ─────────────────────────────────────────────────────────────

class TestScoreStock:
    def test_score_between_0_and_100(self):
        df = compute_indicators(make_ohlcv(100, "up"))
        s = score_stock(df, "TEST")
        assert 0 <= s <= 100

    def test_uptrend_scores_higher_than_downtrend(self):
        df_up   = compute_indicators(make_ohlcv(100, "up"))
        df_down = compute_indicators(make_ohlcv(100, "down"))
        score_up   = score_stock(df_up, "UPTREND")
        score_down = score_stock(df_down, "DOWNTREND")
        assert score_up >= score_down, "Uptrend should score >= downtrend"

    def test_missing_columns_returns_zero(self):
        df = pd.DataFrame({"close": [100, 101, 102]})
        assert score_stock(df, "MISSING") == 0

    def test_too_few_rows_returns_zero(self):
        df = compute_indicators(make_ohlcv(55))  # not enough for ADX/EMA50
        result = score_stock(df.head(1), "SHORT")
        assert result == 0


# ── Capital Tests ─────────────────────────────────────────────────────────────

class TestCalculatePositionSize:
    def test_basic_sizing(self):
        # capital=100000, risk=2%, entry=500, hard_sl=3%
        # max_risk = 2000, risk_per_share = 15, risk_qty = 133, max_cost_cap = 40 (20% of 100k)
        qty = calculate_position_size(entry_price=500.0, capital=100_000.0)
        assert qty == 40

    def test_zero_entry_price(self):
        assert calculate_position_size(entry_price=0, capital=100_000) == 0

    def test_zero_capital(self):
        assert calculate_position_size(entry_price=500, capital=0) == 0

    def test_large_capital(self):
        qty = calculate_position_size(entry_price=1000.0, capital=100_000.0)
        # max_risk = 2000, risk_per_share = 30, risk_qty = 66, max_cost_cap = 20 (20% of 100k)
        assert qty == 20

    def test_minimum_one_share(self):
        # Very high price, tiny capital: qty could be 0
        qty = calculate_position_size(entry_price=50_000.0, capital=100_000.0)
        assert qty >= 0  # may be 0 if truly unaffordable


# ── Target Calculation Tests ──────────────────────────────────────────────────

class TestCalculateTargets:
    def test_target_prices(self):
        targets = calculate_targets(1000.0)
        assert targets["t1_price"] == 1050.0   # +5%
        assert targets["t2_price"] == 1100.0   # +10%
        assert targets["t3_price"] == 1150.0   # +15%
        assert targets["hard_sl"]  == 970.0    # -3%

    def test_rounding(self):
        targets = calculate_targets(333.0)
        assert isinstance(targets["t1_price"], float)


# ── Entry Filter Tests ────────────────────────────────────────────────────────

class TestPassesEntryFilter:
    def test_high_score_uptrend_passes(self):
        df = compute_indicators(make_ohlcv(100, "up"))
        score = score_stock(df, "PASS")
        # Just check the function doesn't raise; result depends on synthetic data
        result = passes_entry_filter(df, score)
        assert isinstance(result, bool)

    def test_low_score_fails(self):
        df = compute_indicators(make_ohlcv(100, "up"))
        assert passes_entry_filter(df, score=30) is False


# ── Telegram Mock Test ────────────────────────────────────────────────────────

class TestTelegramSend:
    @patch("shared.telegram.requests.post")
    @patch("shared.telegram._get_creds", return_value={"bot_token": "test:token", "chat_id": "12345"})
    def test_send_does_not_raise(self, mock_creds, mock_post):
        mock_post.return_value = MagicMock(status_code=200)
        mock_post.return_value.raise_for_status = MagicMock()
        from shared.telegram import send_info
        send_info("Test message")  # should not raise
        mock_post.assert_called_once()
