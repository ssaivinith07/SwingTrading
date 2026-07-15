"""
tests/test_settings.py — Unit tests for config/settings.py and runtime /set commands.
Verifies defaults, DynamoDB overrides, and the handler _is_paper_trade / _max_positions / _risk_pct helpers.
Run with: python -m pytest tests/ -v
"""
import sys
import os
import importlib
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from unittest.mock import patch
import pytest


class TestConfigDefaults:
    def test_paper_trade_default_is_true(self):
        # IS_PAPER_TRADE env var defaults to "true" if not set
        import importlib
        with patch.dict(os.environ, {}, clear=False):
            import config.settings as s
            importlib.reload(s)
            assert s.PAPER_TRADE is True

    def test_paper_trade_env_override(self):
        import importlib
        with patch.dict(os.environ, {"IS_PAPER_TRADE": "false"}):
            import config.settings as s
            importlib.reload(s)
            assert s.PAPER_TRADE is False

    def test_risk_per_trade_pct(self):
        from config.settings import RISK_PER_TRADE_PCT
        assert 0 < RISK_PER_TRADE_PCT <= 10

    def test_hard_sl_pct(self):
        from config.settings import HARD_SL_PCT
        assert 0 < HARD_SL_PCT <= 10

    def test_tranche_totals_100_pct(self):
        from config.settings import TRANCHE_1_QTY_PCT, TRANCHE_2_QTY_PCT, TRANCHE_3_QTY_PCT
        assert TRANCHE_1_QTY_PCT + TRANCHE_2_QTY_PCT + TRANCHE_3_QTY_PCT == 100

    def test_initial_capital_positive(self):
        from config.settings import INITIAL_CAPITAL
        assert INITIAL_CAPITAL > 0

    def test_max_positions_positive(self):
        from config.settings import MAX_POSITIONS
        assert MAX_POSITIONS > 0

    def test_stock_universe_not_empty(self):
        from config.settings import STOCK_UNIVERSE
        assert len(STOCK_UNIVERSE) > 0
        # All symbols should be non-empty strings
        assert all(isinstance(s, str) and s for s in STOCK_UNIVERSE)

    def test_table_names_defined(self):
        from config.settings import TABLE_TRADES, TABLE_SETTINGS, TABLE_SCAN_RESULTS
        assert TABLE_TRADES
        assert TABLE_SETTINGS
        assert TABLE_SCAN_RESULTS


class TestRuntimeHelpers:
    """
    Tests for the DynamoDB-backed runtime helper functions in telegram_bot/handler.py.

    NOTE: 'lambda' is a Python keyword; use importlib to load the package.
    We patch the dynamo `get_setting` in the handler's namespace via patch.object
    to avoid the keyword restriction.
    """

    @classmethod
    def _handler(cls):
        """Load lambda.telegram_bot.handler once via importlib."""
        return importlib.import_module("lambda.telegram_bot.handler")

    def test_is_paper_trade_reads_dynamo(self):
        h = self._handler()
        with patch.object(h, "get_setting", return_value=True):
            assert h._is_paper_trade() is True

    def test_is_paper_trade_falls_back_to_default(self):
        h = self._handler()
        from config.settings import PAPER_TRADE
        with patch.object(h, "get_setting", return_value=None):
            assert h._is_paper_trade() == PAPER_TRADE

    def test_max_positions_reads_dynamo(self):
        h = self._handler()
        with patch.object(h, "get_setting", return_value=3):
            assert h._max_positions() == 3

    def test_max_positions_falls_back_to_default(self):
        h = self._handler()
        from config.settings import MAX_POSITIONS
        with patch.object(h, "get_setting", return_value=None):
            assert h._max_positions() == MAX_POSITIONS

    def test_risk_pct_reads_dynamo(self):
        h = self._handler()
        with patch.object(h, "get_setting", return_value=1.5):
            assert h._risk_pct() == 1.5

    def test_risk_pct_falls_back_to_default(self):
        h = self._handler()
        from config.settings import RISK_PER_TRADE_PCT
        with patch.object(h, "get_setting", return_value=None):
            assert h._risk_pct() == RISK_PER_TRADE_PCT
