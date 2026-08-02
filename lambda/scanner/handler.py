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
    to_date = datetime.now(IST).date()
    from_date = to_date - timedelta(days=140)

    universe = get_stock_universe(fallback=STOCK_UNIVERSE)
    logger.info("Scanning %d symbols across all active strategies", len(universe))
    
    from shared.strategies.registry import get_all_strategies
    strategies = get_all_strategies()

    # Dictionary mapping strategy_id -> list of candidate dicts
    strategy_candidates = {strat.strategy_id: [] for strat in strategies}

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
                continue

            df = pd.DataFrame(candles)
            df = df.rename(columns={"date": "date", "open": "open", "high": "high",
                                     "low": "low", "close": "close", "volume": "volume"})
            df = compute_indicators(df)

            # Score symbol against each strategy
            for strat in strategies:
                score = strat.score_stock(df, symbol)
                if score >= strat.min_score_for_entry:
                    signals = strat.get_signal_labels(df)
                    strategy_candidates[strat.strategy_id].append({
                        "symbol": symbol,
                        "score": score,
                        "strategy_id": strat.strategy_id,
                        "price": round(float(df["close"].iloc[-1]), 2),
                        "rsi": round(float(df["RSI_14"].iloc[-1]), 2) if "RSI_14" in df.columns else None,
                        "signals": signals,
                    })

        except Exception as e:
            logger.warning("Error scanning %s: %s", symbol, e)

    # Sort each strategy's candidates and take top 10
    final_results = {}
    top_momentum = []

    for strat_id, candidates in strategy_candidates.items():
        candidates.sort(key=lambda x: x["score"], reverse=True)
        top10 = candidates[:10]
        final_results[strat_id] = top10
        if strat_id == "momentum":
            top_momentum = top10

    now_str = datetime.now(IST).isoformat()
    # Save combined strategy results to DynamoDB
    save_scan_results(scan_date=today_str, results=_to_dynamo_safe(final_results), timestamp=now_str)
    
    # Notify telegram with momentum (or primary strategy) scan results
    send_scan_results(top_momentum if top_momentum else (list(final_results.values())[0] if final_results else []))

    logger.info("Multi-strategy scan complete for %s. Strategies scanned: %s", today_str, list(final_results.keys()))

    return {"status": "ok", "scan_date": today_str, "strategies": list(final_results.keys())}


# ── Helpers ───────────────────────────────────────────────────────────────────

_instrument_map: dict = {}

def _get_instrument_token(symbol: str) -> int | None:
    """Resolve NSE symbol to Kite instrument token (cached in-memory)."""
    global _instrument_map
    if not _instrument_map:
        instruments = invoke_kite("instruments", "NSE")
        _instrument_map = {i["tradingsymbol"]: i["instrument_token"] for i in instruments}
    return _instrument_map.get(symbol)
