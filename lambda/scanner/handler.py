"""
lambda/scanner/handler.py — Morning stock scanner Lambda.
Triggered at 9:00 AM IST Mon-Fri via EventBridge.
Scores every stock in the universe and saves top 10 to DynamoDB.
"""
import json
import logging
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pandas as pd

from config.settings import RSI_MAX, RSI_MIN, STOCK_UNIVERSE, TIMEZONE, VOLUME_SPIKE_RATIO
from shared.dynamo import get_setting, save_scan_results
from shared.indicators import compute_indicators, score_stock
from shared.kite_client import get_stock_universe
from shared.kite_proxy_client import invoke_kite
from shared.telegram import send_error, send_scan_results

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

IST = timezone(timedelta(hours=5, minutes=30))


def _to_dynamo_safe(obj):
    """Recursively convert floats to Decimal for DynamoDB compatibility."""
    if isinstance(obj, list):
        return [_to_dynamo_safe(i) for i in obj]
    if isinstance(obj, dict):
        return {k: _to_dynamo_safe(v) for k, v in obj.items()}
    if isinstance(obj, float):
        return Decimal(str(obj))
    return obj


def handler(event, context):
    logger.info("Scanner Lambda started | event=%s", json.dumps(event))
    suppress_positions = event.get("suppress_positions", False) if isinstance(event, dict) else False

    # Master kill-switch — checked before anything else
    if get_setting("bot_enabled") is False:
        logger.info("Bot disabled (bot_enabled=False) — skipping scan")
        return {"status": "disabled"}

    # Check if bot is paused
    if get_setting("is_paused") in (True, "true", "1"):
        logger.info("Bot is paused — skipping scan")
        return {"status": "paused"}

    today_str = datetime.now(IST).strftime("%Y-%m-%d")
    # Fetch candles for last 100 trading days (approx 140 calendar days)
    to_date = datetime.now(IST).date()
    from_date = to_date - timedelta(days=140)

    universe = get_stock_universe(fallback=STOCK_UNIVERSE)
    logger.info("Scanning %d symbols", len(universe))
    scored = []

    for symbol in universe:
        try:
            instrument_token = _get_instrument_token(symbol)
            if not instrument_token:
                continue

            candles = invoke_kite(
                "historical_data",
                instrument_token,
                from_date=str(from_date),
                to_date=str(to_date),
                interval="day",
            )
            if not candles or len(candles) < 60:
                logger.debug("%s: not enough candles (%d)", symbol, len(candles) if candles else 0)
                continue

            df = pd.DataFrame(candles)
            df = df.rename(columns={"date": "date", "open": "open", "high": "high",
                                     "low": "low", "close": "close", "volume": "volume"})
            df = compute_indicators(df)
            s = score_stock(df, symbol)

            # PLACEHOLDER — signal labels shown in the Telegram scan message.
            # Mirror whatever conditions you implement in score_stock().
            last = df.iloc[-1]
            prev = df.iloc[-2]
            signals = []
            if "RSI_14" in df.columns:
                rsi = float(last["RSI_14"])
                if RSI_MIN <= rsi <= RSI_MAX:
                    signals.append("RSI✓")
            if "MACD_12_26_9" in df.columns and "MACDs_12_26_9" in df.columns:
                if float(last["MACD_12_26_9"]) > float(last["MACDs_12_26_9"]) and \
                   float(prev["MACD_12_26_9"]) <= float(prev["MACDs_12_26_9"]):
                    signals.append("MACD✗")  # fresh crossover
                elif float(last["MACDh_12_26_9"]) > 0:
                    signals.append("MACD+")
            if "EMA_20" in df.columns and "EMA_50" in df.columns:
                price = float(last["close"])
                if price > float(last["EMA_20"]) > float(last["EMA_50"]):
                    signals.append("EMA✓")
            if "ADX_14" in df.columns and float(last["ADX_14"]) > 25:
                signals.append("ADX✓")
            avg_vol = df["volume"].tail(20).mean()
            if avg_vol > 0 and float(last["volume"]) > avg_vol * VOLUME_SPIKE_RATIO:
                signals.append("VOL✓")

            scored.append({
                "symbol": symbol,
                "score": s,
                "price": round(float(df["close"].iloc[-1]), 2),
                "rsi": round(float(df["RSI_14"].iloc[-1]), 2) if "RSI_14" in df.columns else None,
                "signals": signals,
            })

        except Exception as e:
            logger.warning("Error scanning %s: %s", symbol, e)

    # Sort by score descending, take top 10
    scored.sort(key=lambda x: x["score"], reverse=True)
    top10 = scored[:10]

    now_str = datetime.now(IST).isoformat()
    save_scan_results(scan_date=today_str, results=_to_dynamo_safe(top10), timestamp=now_str)
    send_scan_results(top10)

    logger.info("Scan complete. Top symbol=%s score=%d",
                top10[0]["symbol"] if top10 else "None",
                top10[0]["score"] if top10 else 0)

    return {"status": "ok", "scan_date": today_str, "top_count": len(top10)}


# ── Helpers ───────────────────────────────────────────────────────────────────

_instrument_map: dict = {}

def _get_instrument_token(symbol: str) -> int | None:
    """Resolve NSE symbol to Kite instrument token (cached in-memory)."""
    global _instrument_map
    if not _instrument_map:
        instruments = invoke_kite("instruments", "NSE")
        _instrument_map = {i["tradingsymbol"]: i["instrument_token"] for i in instruments}
    return _instrument_map.get(symbol)
