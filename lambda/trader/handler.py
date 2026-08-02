"""
lambda/trader/handler.py — Trade execution Lambda.
Reads today's scan results, checks entry conditions, places buy orders,
stores trades in DynamoDB, and places 3 GTT sell orders for tranche exits.
"""
import json
import logging
import uuid
from datetime import datetime, timedelta, timezone

import pandas as pd

from config.settings import (
    HARD_SL_PCT,
    MAX_STOCK_PRICE as _MAX_STOCK_PRICE_DEFAULT,
    PAPER_TRADE as _PAPER_TRADE_DEFAULT,
    TRANCHE_1_PCT,
    TRANCHE_1_QTY_PCT,
    TRANCHE_2_PCT,
    TRANCHE_2_QTY_PCT,
    TRANCHE_3_PCT,
    TRANCHE_3_QTY_PCT,
)
from shared.capital import can_open_new_trade, calculate_position_size, get_available_capital, get_capital
from shared.dynamo import (
    get_scan_results,
    get_setting,
    save_trade,
    symbol_has_open_trade,
    update_trade,
)
from shared.indicators import calculate_targets, compute_indicators, passes_entry_filter
from shared.kite_proxy_client import invoke_kite
from shared.telegram import send_error, send_morning_positions, send_trade_entry

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

IST = timezone(timedelta(hours=5, minutes=30))


def _is_paper_trade() -> bool:
    v = get_setting("paper_trade")
    return _PAPER_TRADE_DEFAULT if v is None else bool(v)


def _max_stock_price() -> float:
    v = get_setting("max_stock_price")
    return _MAX_STOCK_PRICE_DEFAULT if v is None else float(v)


def handler(event, context):
    logger.info("Trader Lambda started | paper_trade=%s", _is_paper_trade())

    # Master kill-switch — checked before anything else
    if get_setting("bot_enabled") is False:
        logger.info("Bot disabled (bot_enabled=False) — skipping trade execution")
        return {"status": "disabled"}

    if get_setting("is_paused") in (True, "true", "1"):
        logger.info("Bot is paused — skipping trade execution")
        return {"status": "paused"}

    today_str = datetime.now(IST).strftime("%Y-%m-%d")

    # Morning open positions summary — sent here (9:15 AM) so LTP is valid after market open
    from shared.dynamo import scan_open_trades
    open_trades = scan_open_trades()
    if open_trades:
        symbols = [t["symbol"] for t in open_trades]
        try:
            nse_syms = [f"NSE:{s}" for s in symbols]
            quotes = invoke_kite("ltp", nse_syms)
            ltp_map = {s: quotes[f"NSE:{s}"]["last_price"] for s in symbols if f"NSE:{s}" in quotes}
        except Exception:
            ltp_map = {}
        send_morning_positions(open_trades, ltp_map)

    raw_candidates = get_scan_results(today_str)

    if not raw_candidates:
        logger.info("No scan results for %s — nothing to trade", today_str)
        return {"status": "no_candidates"}

    # Normalize candidates into list of (candidate_dict, strategy_id) tuples
    candidate_items = []
    if isinstance(raw_candidates, dict):
        for strat_id, items in raw_candidates.items():
            if isinstance(items, list):
                for item in items:
                    candidate_items.append((item, strat_id))
    elif isinstance(raw_candidates, list):
        for item in raw_candidates:
            candidate_items.append((item, item.get("strategy_id", "momentum")))

    trades_placed = 0

    from config.settings import MAX_POSITIONS_PER_STRATEGY
    from shared.dynamo import scan_open_trades_by_strategy
    from shared.strategies.registry import get_strategy

    for candidate, strat_id in candidate_items:
        symbol = candidate["symbol"]
        score = candidate["score"]

        try:
            # Per-strategy position cap check
            strat_open_trades = scan_open_trades_by_strategy(strat_id)
            if len(strat_open_trades) >= MAX_POSITIONS_PER_STRATEGY:
                logger.info("Strategy %s reached max position limit (%d) — skip %s",
                            strat_id, MAX_POSITIONS_PER_STRATEGY, symbol)
                continue

            # Duplicate check across all open trades
            if symbol_has_open_trade(symbol):
                logger.info("%s: already have open position — skip", symbol)
                continue

            # Re-validate entry conditions with fresh data
            df = _fetch_candles(symbol)
            if df is None:
                continue

            df = compute_indicators(df)
            if not passes_entry_filter(df, score, strategy_id=strat_id):
                logger.info("%s: failed entry filter at execution time for strategy %s", symbol, strat_id)
                continue

            try:
                ltp_data = invoke_kite("ltp", [f"NSE:{symbol}"])
                entry_price = float(ltp_data[f"NSE:{symbol}"]["last_price"])
                if entry_price <= 0:
                    raise ValueError("LTP returned 0")
                logger.info("%s: using live LTP ₹%.2f as entry price", symbol, entry_price)
            except Exception as e:
                logger.warning("%s: LTP fetch failed (%s), falling back to close price", symbol, e)
                entry_price = float(df["close"].iloc[-1])

            max_price = _max_stock_price()
            if entry_price > max_price:
                logger.info("%s: price ₹%.2f exceeds max_stock_price ₹%.2f — skip",
                            symbol, entry_price, max_price)
                continue

            if not can_open_new_trade(entry_price):
                logger.info("Cannot open trade for %s — capital/global position limit", symbol)
                break

            qty = calculate_position_size(entry_price, get_available_capital())
            if qty < 1:
                logger.info("%s: quantity rounded to 0 — skip", symbol)
                continue

            targets = calculate_targets(entry_price, strategy_id=strat_id)

            trade_id = f"{strat_id.upper()}-{symbol}-{uuid.uuid4().hex[:6]}"
            entry_time = datetime.now(IST).isoformat()

            kite_order_id = _place_buy_order(symbol, qty, entry_price)

            t1_qty = max(1, int(qty * TRANCHE_1_QTY_PCT / 100))
            t2_qty = max(1, int(qty * TRANCHE_2_QTY_PCT / 100))
            t3_qty = max(0, qty - t1_qty - t2_qty)

            if t3_qty == 0 and t2_qty > 1:
                t2_qty -= 1
                t3_qty = 1
            if t2_qty == 0:
                t1_qty = max(1, qty - 1)
                t2_qty = qty - t1_qty
                t3_qty = 0

            trade = {
                "trade_id": trade_id,
                "strategy_id": strat_id,
                "symbol": symbol,
                "entry_price": entry_price,
                "quantity": qty,
                "entry_time": entry_time,
                "status": "open",
                "current_sl": targets["hard_sl"],
                "kite_order_id": kite_order_id or "",
                "paper_trade": _is_paper_trade(),
                "tranches": {
                    "T1": {"qty": t1_qty, "target": targets["t1_price"], "status": "pending"},
                    "T2": {"qty": t2_qty, "target": targets["t2_price"], "status": "pending"},
                    "T3": {"qty": t3_qty, "target": targets["t3_price"], "status": "skipped" if t3_qty == 0 else "pending"},
                },
                "exit_price": 0.0,
                "pnl": 0.0,
            }

            if save_trade(trade):
                # Place 3 GTT OCO orders (SL + target per tranche) — live only
                gtt_ids = _place_oco_orders(
                    symbol, entry_price, targets, t1_qty, t2_qty, t3_qty
                )
                if gtt_ids:
                    update_trade(trade_id, {"gtt_ids": gtt_ids})

                send_trade_entry(
                    symbol, entry_price, qty,
                    targets["t1_price"], targets["t2_price"], targets["t3_price"],
                    targets["hard_sl"],
                    capital=get_capital(),
                )
                trades_placed += 1
                logger.info("Trade placed: %s qty=%d entry=%.2f", symbol, qty, entry_price)

        except Exception as e:
            msg = f"Error placing trade for {symbol}: {e}"
            logger.error(msg)
            send_error(msg)

    return {"status": "ok", "trades_placed": trades_placed}


# ── Helpers ───────────────────────────────────────────────────────────────────

def _fetch_candles(symbol: str):
    """Fetch last 100 daily candles and return as DataFrame, or None on error."""
    from datetime import date

    try:
        instruments = invoke_kite("instruments", "NSE")
        token_map = {i["tradingsymbol"]: i["instrument_token"] for i in instruments}
        token = token_map.get(symbol)
        if not token:
            return None

        to_date = datetime.now(IST).date()
        from_date = to_date - timedelta(days=140)
        candles = invoke_kite(
            "historical_data", token,
            from_date=str(from_date), to_date=str(to_date), interval="day"
        )
        if not candles or len(candles) < 60:
            return None

        return pd.DataFrame(candles)
    except Exception as e:
        logger.warning("_fetch_candles(%s): %s", symbol, e)
        return None


def _tick(price: float, tick: float = 0.10) -> float:
    """Round price to the nearest tick size.

    NSE stocks have tick size of either 0.05 or 0.10. Using 0.10 as the
    default is safe for both — a 0.10-multiple is always a valid 0.05-multiple.
    Using 0.05 causes Kite to reject orders for 0.10-tick stocks like LAURUSLABS.
    """
    return round(round(price / tick) * tick, 2)


def _place_buy_order(symbol: str, qty: int, price: float) -> str | None:
    """Place a limit buy order. Returns Kite order_id or None in paper mode."""
    if _is_paper_trade():
        logger.info("[PAPER] BUY %s qty=%d @ ₹%.2f", symbol, qty, price)
        return "PAPER_ORDER"

    # Kite API does not allow plain MARKET orders — use LIMIT with 0.2% slippage
    # buffer above LTP. Price must be a multiple of the tick size (0.05).
    limit_price = _tick(price * 1.002)
    order_id = invoke_kite(
        "place_order",
        variety="regular",
        exchange="NSE",
        tradingsymbol=symbol,
        transaction_type="BUY",
        quantity=qty,
        product="CNC",
        order_type="LIMIT",
        price=limit_price,
    )
    logger.info("Buy order placed: %s order_id=%s", symbol, order_id)
    return str(order_id)


def _place_oco_orders(symbol: str, entry_price: float, targets: dict,
                      t1_qty: int, t2_qty: int, t3_qty: int) -> dict:
    """
    Place 3 GTT OCO orders — one per tranche.
    Each OCO has two legs: SL trigger (lower) + target trigger (upper).
    Kite cancels the other leg when one fires.
    Returns dict of GTT IDs: {"T1": id, "T2": id, "T3": id}
    In paper mode returns empty dict (nothing placed).
    """
    if _is_paper_trade():
        logger.info("[PAPER] OCO GTT orders for %s: SL=%.2f T1=%.2f T2=%.2f T3=%.2f",
                    symbol, targets["hard_sl"],
                    targets["t1_price"], targets["t2_price"], targets["t3_price"])
        return {}

    sl_price = targets["hard_sl"]
    gtt_ids = {}

    for label, qty_t, target_price in [
        ("T1", t1_qty, targets["t1_price"]),
        ("T2", t2_qty, targets["t2_price"]),
        ("T3", t3_qty, targets["t3_price"]),
    ]:
        if qty_t < 1:
            logger.info("Skipping GTT %s for %s — qty=%d", label, symbol, qty_t)
            continue
        try:
            gtt_id = invoke_kite(
                "place_gtt",
                trigger_type="two-leg",
                tradingsymbol=symbol,
                exchange="NSE",
                trigger_values=[_tick(sl_price), _tick(target_price)],
                last_price=_tick(entry_price),
                orders=[
                    {   # SL leg — limit sell when SL triggers; price 2% below
                        # trigger ensures fill on the way down (Kite disallows MARKET).
                        "exchange": "NSE",
                        "tradingsymbol": symbol,
                        "transaction_type": "SELL",
                        "quantity": qty_t,
                        "product": "CNC",
                        "order_type": "LIMIT",
                        "price": _tick(sl_price * 0.98),
                    },
                    {   # Target leg — limit sell when price rises to target
                        "exchange": "NSE",
                        "tradingsymbol": symbol,
                        "transaction_type": "SELL",
                        "quantity": qty_t,
                        "product": "CNC",
                        "order_type": "LIMIT",
                        "price": _tick(target_price),
                    },
                ],
            )
            # Kite place_gtt returns {"trigger_id": <int>} — store just the integer ID.
            trigger_id = gtt_id["trigger_id"] if isinstance(gtt_id, dict) else int(gtt_id)
            gtt_ids[label] = trigger_id
            logger.info("OCO GTT placed %s %s: sl=%.2f target=%.2f id=%s",
                        symbol, label, sl_price, target_price, trigger_id)
        except Exception as e:
            logger.warning("OCO GTT failed %s %s: %s", symbol, label, e)

    return gtt_ids
