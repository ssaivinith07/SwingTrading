"""
tests/test_dynamo.py — Unit tests for shared/dynamo.py (all DynamoDB operations).
All AWS calls are mocked — no real AWS credentials needed.
Run with: python -m pytest tests/ -v
"""
import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from decimal import Decimal
from unittest.mock import MagicMock, patch, call
import pytest


# ── Helpers ───────────────────────────────────────────────────────────────────

def _make_table_mock():
    """Return a MagicMock that behaves like a boto3 DynamoDB Table resource."""
    return MagicMock()


# ── get_setting / put_setting ─────────────────────────────────────────────────

class TestGetSetting:
    @patch("shared.dynamo._table")
    def test_returns_value_when_present(self, mock_table):
        mock_table.return_value.get_item.return_value = {
            "Item": {"key": "capital", "value": Decimal("10000")}
        }
        from shared.dynamo import get_setting
        result = get_setting("capital")
        assert result == Decimal("10000")

    @patch("shared.dynamo._table")
    def test_returns_none_when_missing(self, mock_table):
        mock_table.return_value.get_item.return_value = {}
        from shared.dynamo import get_setting
        result = get_setting("nonexistent_key")
        assert result is None

    @patch("shared.dynamo._table")
    def test_returns_bool_false(self, mock_table):
        mock_table.return_value.get_item.return_value = {
            "Item": {"key": "bot_enabled", "value": False}
        }
        from shared.dynamo import get_setting
        result = get_setting("bot_enabled")
        assert result is False


class TestPutSetting:
    @patch("shared.dynamo._table")
    def test_calls_put_item(self, mock_table):
        tbl = _make_table_mock()
        mock_table.return_value = tbl
        from shared.dynamo import put_setting
        put_setting("is_paused", True)
        tbl.put_item.assert_called_once()
        call_kwargs = tbl.put_item.call_args[1]
        assert call_kwargs["Item"]["key"] == "is_paused"
        assert call_kwargs["Item"]["value"] is True


# ── save_trade / update_trade / get_trade ─────────────────────────────────────

class TestSaveTrade:
    @patch("shared.dynamo._table")
    def test_returns_true_on_success(self, mock_table):
        tbl = _make_table_mock()
        mock_table.return_value = tbl
        tbl.put_item.return_value = {}
        from shared.dynamo import save_trade
        result = save_trade({
            "trade_id": "abc-123",
            "symbol": "RELIANCE",
            "entry_price": 2500.0,
            "quantity": 4,
            "status": "open",
            "pnl": 0.0,
            "paper_trade": True,
        })
        assert result is True
        tbl.put_item.assert_called_once()

    @patch("shared.dynamo._table")
    def test_returns_false_on_duplicate(self, mock_table):
        from botocore.exceptions import ClientError
        tbl = _make_table_mock()
        mock_table.return_value = tbl
        tbl.put_item.side_effect = ClientError(
            {"Error": {"Code": "ConditionalCheckFailedException", "Message": "Duplicate"}},
            "PutItem"
        )
        from shared.dynamo import save_trade
        result = save_trade({"trade_id": "abc-123", "symbol": "RELIANCE", "entry_price": 2500.0,
                             "quantity": 4, "status": "open", "pnl": 0.0})
        assert result is False


class TestUpdateTrade:
    @patch("shared.dynamo._table")
    def test_update_item_called(self, mock_table):
        tbl = _make_table_mock()
        mock_table.return_value = tbl
        from shared.dynamo import update_trade
        update_trade("abc-123", {"status": "closed", "pnl": 150.0})
        tbl.update_item.assert_called_once()
        call_kwargs = tbl.update_item.call_args[1]
        assert call_kwargs["Key"] == {"trade_id": "abc-123"}
        assert "SET" in call_kwargs["UpdateExpression"]


class TestGetTrade:
    @patch("shared.dynamo._table")
    def test_returns_trade_dict(self, mock_table):
        tbl = _make_table_mock()
        mock_table.return_value = tbl
        tbl.get_item.return_value = {
            "Item": {"trade_id": "abc-123", "symbol": "RELIANCE", "pnl": Decimal("150")}
        }
        from shared.dynamo import get_trade
        trade = get_trade("abc-123")
        assert trade["symbol"] == "RELIANCE"
        assert float(trade["pnl"]) == 150.0

    @patch("shared.dynamo._table")
    def test_returns_none_when_not_found(self, mock_table):
        mock_table.return_value.get_item.return_value = {}
        from shared.dynamo import get_trade
        assert get_trade("missing") is None


# ── scan_open_trades ──────────────────────────────────────────────────────────

class TestScanOpenTrades:
    @patch("shared.dynamo._table")
    def test_filters_open_status(self, mock_table):
        # scan_open_trades() uses DynamoDB FilterExpression server-side.
        # The mock simulates DynamoDB by returning only the items that pass
        # the filter (status == 'open') — as the real DB would.
        tbl = _make_table_mock()
        mock_table.return_value = tbl
        tbl.scan.return_value = {
            "Items": [
                {"trade_id": "1", "symbol": "RELIANCE", "status": "open", "pnl": Decimal("0")},
            ]
        }
        from shared.dynamo import scan_open_trades
        result = scan_open_trades()
        assert len(result) == 1
        assert result[0]["symbol"] == "RELIANCE"
        assert result[0]["status"] == "open"

    @patch("shared.dynamo._table")
    def test_returns_empty_list_when_none(self, mock_table):
        mock_table.return_value.scan.return_value = {"Items": []}
        from shared.dynamo import scan_open_trades
        assert scan_open_trades() == []


# ── get_trades_for_today ──────────────────────────────────────────────────────

class TestGetTradesToday:
    @patch("shared.dynamo._table")
    def test_returns_todays_trades(self, mock_table):
        # get_trades_for_today() uses DynamoDB FilterExpression server-side.
        # The mock simulates DynamoDB by returning only the items that match
        # begins_with(today) — as the real DB would.
        from datetime import datetime, timezone
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")

        tbl = _make_table_mock()
        mock_table.return_value = tbl
        tbl.scan.return_value = {
            "Items": [
                {"trade_id": "1", "symbol": "RELIANCE", "entry_time": f"{today}T09:15:00+00:00", "pnl": Decimal("0")},
            ]
        }
        from shared.dynamo import get_trades_for_today
        result = get_trades_for_today()
        assert len(result) == 1
        assert result[0]["symbol"] == "RELIANCE"


# ── save_scan_results / get_scan_results ──────────────────────────────────────

class TestScanResults:
    @patch("shared.dynamo._table")
    def test_save_scan_results_called(self, mock_table):
        tbl = _make_table_mock()
        mock_table.return_value = tbl
        from shared.dynamo import save_scan_results
        save_scan_results("2026-05-03", [{"symbol": "RELIANCE", "score": 82}], "09:00:00")
        tbl.put_item.assert_called_once()

    @patch("shared.dynamo._table")
    def test_get_scan_results_returns_list(self, mock_table):
        tbl = _make_table_mock()
        mock_table.return_value = tbl
        tbl.get_item.return_value = {
            "Item": {"scan_date": "2026-05-03", "results": [{"symbol": "RELIANCE", "score": 82}]}
        }
        from shared.dynamo import get_scan_results
        result = get_scan_results("2026-05-03")
        assert result[0]["symbol"] == "RELIANCE"

    @patch("shared.dynamo._table")
    def test_get_scan_results_empty(self, mock_table):
        mock_table.return_value.get_item.return_value = {}
        from shared.dynamo import get_scan_results
        assert get_scan_results("2026-01-01") == []
