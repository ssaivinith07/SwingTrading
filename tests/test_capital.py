"""
tests/test_capital.py — Unit tests for shared/capital.py.
All DynamoDB calls are mocked.
Run with: python -m pytest tests/ -v
"""
import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from decimal import Decimal
from unittest.mock import patch, MagicMock
import pytest


class TestGetCapital:
    @patch("shared.capital.get_setting", return_value=Decimal("15000"))
    def test_returns_setting_value(self, _):
        from shared.capital import get_capital
        assert get_capital() == 15000.0

    @patch("shared.capital.get_setting", return_value=None)
    def test_falls_back_to_initial_capital(self, _):
        from shared.capital import get_capital
        from config.settings import INITIAL_CAPITAL
        assert get_capital() == float(INITIAL_CAPITAL)


class TestSetCapital:
    @patch("shared.capital.put_setting")
    def test_persists_rounded_value(self, mock_put):
        from shared.capital import set_capital
        set_capital(12345.678)
        mock_put.assert_called_once()
        args = mock_put.call_args[0]
        assert args[0] == "capital"
        assert float(args[1]) == 12345.68  # rounded to 2dp


class TestCanOpenNewTrade:
    @patch("shared.capital.scan_open_trades", return_value=[])
    @patch("shared.capital.get_setting", return_value=5)   # max_positions=5
    @patch("shared.capital.get_capital", return_value=10000.0)
    def test_can_open_when_no_positions(self, *_):
        from shared.capital import can_open_new_trade
        assert can_open_new_trade(entry_price=500.0) is True

    @patch("shared.capital.scan_open_trades", return_value=[{} for _ in range(5)])
    @patch("shared.capital.get_setting", return_value=5)
    @patch("shared.capital.get_capital", return_value=10000.0)
    def test_cannot_open_at_max_positions(self, *_):
        from shared.capital import can_open_new_trade
        assert can_open_new_trade(entry_price=500.0) is False

    @patch("shared.capital.scan_open_trades", return_value=[
        {"entry_price": 500.0, "quantity": 18},  # deployed = 9000
    ])
    @patch("shared.capital.get_setting", return_value=5)
    @patch("shared.capital.get_capital", return_value=10000.0)
    def test_cannot_open_when_insufficient_capital(self, *_):
        from shared.capital import can_open_new_trade
        # available = 10000 - 9000 = 1000
        # entry=5000, qty=calculate_position_size(5000,10000)=1, cost=5000
        # 5000 > 1000 → False
        assert can_open_new_trade(entry_price=5000.0) is False


class TestCalculatePositionSize:
    def test_standard_sizing(self):
        from shared.capital import calculate_position_size
        # capital=10000, risk=2%, entry=500, sl=3% → qty=13
        qty = calculate_position_size(500.0, 10000.0)
        assert qty == 13

    def test_zero_entry_returns_zero(self):
        from shared.capital import calculate_position_size
        assert calculate_position_size(0.0, 10000.0) == 0

    def test_zero_capital_returns_zero(self):
        from shared.capital import calculate_position_size
        assert calculate_position_size(500.0, 0.0) == 0

    def test_negative_entry_returns_zero(self):
        from shared.capital import calculate_position_size
        assert calculate_position_size(-100.0, 10000.0) == 0
