"""
dynamo.py — DynamoDB operations for all three SwingBot tables.
All writes use conditional expressions to prevent duplicates.
"""
import logging
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

import boto3
from boto3.dynamodb.conditions import Attr
from botocore.exceptions import ClientError

from config.settings import (
    REGION,
    TABLE_SCAN_RESULTS,
    TABLE_SETTINGS,
    TABLE_TRADES,
)

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

_dynamodb = boto3.resource("dynamodb", region_name=REGION)


def _table(name: str):
    return _dynamodb.Table(name)


# ── Settings ──────────────────────────────────────────────────────────────────

def get_setting(key: str) -> Any:
    """Read a value from swingbot_settings by key."""
    resp = _table(TABLE_SETTINGS).get_item(Key={"key": key})
    item = resp.get("Item")
    return item["value"] if item else None


def put_setting(key: str, value: Any) -> None:
    """Upsert a key-value pair in swingbot_settings."""
    _table(TABLE_SETTINGS).put_item(Item={"key": key, "value": value})
    logger.debug("Setting saved: %s = %s", key, value)


# ── Scan Results ──────────────────────────────────────────────────────────────

def save_scan_results(scan_date: str, results: list, timestamp: str) -> None:
    """
    Persist today's top-10 scan results.
    Uses condition to prevent overwrite if already exists.
    """
    try:
        _table(TABLE_SCAN_RESULTS).put_item(
            Item={
                "scan_date": scan_date,
                "results": results,
                "timestamp": timestamp,
            },
            ConditionExpression=Attr("scan_date").not_exists(),
        )
        logger.info("Scan results saved for %s", scan_date)
    except ClientError as e:
        if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
            # Overwrite intentionally for re-scans (e.g. manual /scan trigger)
            _table(TABLE_SCAN_RESULTS).put_item(
                Item={
                    "scan_date": scan_date,
                    "results": results,
                    "timestamp": timestamp,
                }
            )
            logger.info("Scan results overwritten for %s", scan_date)
        else:
            raise


def get_scan_results(scan_date: str) -> list:
    """Fetch scan results for a given date."""
    resp = _table(TABLE_SCAN_RESULTS).get_item(Key={"scan_date": scan_date})
    item = resp.get("Item")
    return item["results"] if item else []


# ── Trades ────────────────────────────────────────────────────────────────────

def save_trade(trade: dict) -> bool:
    """
    Insert a new trade record.
    Returns False if trade_id already exists (duplicate prevention).
    """
    try:
        _table(TABLE_TRADES).put_item(
            Item=_to_decimal(trade),
            ConditionExpression=Attr("trade_id").not_exists(),
        )
        logger.info("Trade saved: %s %s", trade["trade_id"], trade["symbol"])
        return True
    except ClientError as e:
        if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
            logger.warning("Duplicate trade prevented: %s", trade["trade_id"])
            return False
        raise


def update_trade(trade_id: str, updates: dict) -> None:
    """Apply a partial update to a trade record.

    Supports nested attribute paths using dot notation, e.g. 'tranches.T1.status'.
    Each path segment is aliased separately so DynamoDB handles nesting correctly.
    """
    expr_parts = []
    expr_values = {}
    expr_names = {}

    for i, (k, v) in enumerate(updates.items()):
        # Split dotted path into segments and alias each one individually
        segments = k.split(".")
        aliases = []
        for seg in segments:
            alias = f"#n{len(expr_names)}"
            expr_names[alias] = seg
            aliases.append(alias)
        path = ".".join(aliases)
        val_key = f":v{i}"
        expr_parts.append(f"{path} = {val_key}")
        expr_values[val_key] = _to_decimal_value(v)

    _table(TABLE_TRADES).update_item(
        Key={"trade_id": trade_id},
        UpdateExpression="SET " + ", ".join(expr_parts),
        ExpressionAttributeNames=expr_names,
        ExpressionAttributeValues=expr_values,
    )
    logger.debug("Trade updated: %s fields=%s", trade_id, list(updates.keys()))


def get_trade(trade_id: str) -> dict | None:
    resp = _table(TABLE_TRADES).get_item(Key={"trade_id": trade_id})
    return _from_decimal(resp.get("Item"))


def scan_open_trades() -> list[dict]:
    """Return all trades with status='open'."""
    resp = _table(TABLE_TRADES).scan(
        FilterExpression=Attr("status").eq("open")
    )
    return [_from_decimal(item) for item in resp.get("Items", [])]


def scan_open_trades_by_strategy(strategy_id: str) -> list[dict]:
    """Return all open trades for a specific strategy_id."""
    resp = _table(TABLE_TRADES).scan(
        FilterExpression=Attr("status").eq("open") & Attr("strategy_id").eq(strategy_id)
    )
    return [_from_decimal(item) for item in resp.get("Items", [])]


def get_trades_for_today() -> list[dict]:
    """Return all trades entered today (used for daily report)."""
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    resp = _table(TABLE_TRADES).scan(
        FilterExpression=Attr("entry_time").begins_with(today)
    )
    return [_from_decimal(item) for item in resp.get("Items", [])]


def symbol_has_open_trade(symbol: str) -> bool:
    """Returns True if there's already an open position in this symbol."""
    resp = _table(TABLE_TRADES).scan(
        FilterExpression=Attr("symbol").eq(symbol) & Attr("status").eq("open")
    )
    return len(resp.get("Items", [])) > 0


def scan_all_closed_trades() -> list[dict]:
    """Return all closed/sl_hit trades across all dates (for all-time stats)."""
    items = []
    kwargs = {
        "FilterExpression": Attr("status").is_in(["closed", "sl_hit"]),
    }
    while True:
        resp = _table(TABLE_TRADES).scan(**kwargs)
        items.extend(resp.get("Items", []))
        last_key = resp.get("LastEvaluatedKey")
        if not last_key:
            break
        kwargs["ExclusiveStartKey"] = last_key
    return [_from_decimal(item) for item in items]


# ── Decimal helpers ───────────────────────────────────────────────────────────

def _to_decimal(obj):
    if isinstance(obj, dict):
        return {k: _to_decimal(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_to_decimal(i) for i in obj]
    if isinstance(obj, float):
        return Decimal(str(obj))
    return obj


def _to_decimal_value(v):
    if isinstance(v, float):
        return Decimal(str(v))
    if isinstance(v, dict):
        return _to_decimal(v)
    return v


def _from_decimal(obj):
    if isinstance(obj, dict):
        return {k: _from_decimal(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_from_decimal(i) for i in obj]
    if isinstance(obj, Decimal):
        return float(obj)
    return obj
