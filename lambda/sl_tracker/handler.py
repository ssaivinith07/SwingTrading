"""
lambda/sl_tracker/handler.py — Stop Loss & Trailing SL tracker Lambda.
Runs every 5 minutes during market hours via EventBridge.
"""
import json
import logging
from datetime import datetime, timedelta, timezone

from config.settings import HARD_SL_PCT, PAPER_TRADE as _PAPER_TRADE_DEFAULT, TRAILING_SL_LEVELS
from shared.dynamo import get_setting as _get_setting


def _is_paper_trade() -> bool:
    v = _get_setting("paper_trade")
    return _PAPER_TRADE_DEFAULT if v is None else bool(v)
from shared.dynamo import get_setting, scan_open_trades, update_trade
from shared.kite_proxy_client import invoke_kite
from shared.telegram import send_error, send_sl_hit, send_sl_trailed

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

IST = timezone(timedelta(hours=5, minutes=30))


def _parse_gtt_id(raw) -> int:
    """
    Extract an integer GTT trigger_id from whatever format DynamoDB has.
    Handles:
      - int/float: returned directly
      - numeric string "317667934": int cast
      - dict-string "{'trigger_id': 317667934}": ast.literal_eval then extract key
      - dict: extract 'trigger_id' key
    """
    import ast
    if isinstance(raw, (int, float)):
        return int(raw)
    if isinstance(raw, str):
        raw = raw.strip()
        if raw.startswith("{"):
            parsed = ast.literal_eval(raw)
            return int(parsed.get("trigger_id", next(iter(parsed.values()))))
        return int(raw)
    if isinstance(raw, dict):
        return int(raw.get("trigger_id", next(iter(raw.values()))))
    raise ValueError(f"Cannot parse GTT id from: {raw!r}")


def handler(event, context):
    logger.info("SL Tracker Lambda started")

    # Master kill-switch — checked before anything else
    if get_setting("bot_enabled") is False:
        logger.info("Bot disabled (bot_enabled=False) — skipping SL check")
        return {"status": "disabled"}

    if get_setting("is_paused") in (True, "true", "1"):
        logger.info("Bot paused — skipping SL check")
        return {"status": "paused"}

    open_trades = scan_open_trades()
    if not open_trades:
        logger.info("No open trades to track")
        return {"status": "no_open_trades"}

    symbols = [t["symbol"] for t in open_trades]

    # In live mode: check if any GTT orders fired (SL or target hit in Kite)
    if not _is_paper_trade():
        _check_gtt_executions(open_trades)
        _reconcile_holdings(open_trades)
        # Reload open trades — some may now be closed
        open_trades = scan_open_trades()
        if not open_trades:
            return {"status": "ok", "checked": 0}

    # Fetch LTPs in bulk
    ltp_map = _get_ltps(symbols)

    for trade in open_trades:
        symbol = trade["symbol"]
        ltp = ltp_map.get(symbol)
        if ltp is None:
            logger.warning("LTP not available for %s", symbol)
            continue

        try:
            _process_trade(trade, ltp)
        except Exception as e:
            msg = f"SL tracker error for {symbol}: {e}"
            logger.error(msg)
            send_error(msg)

    return {"status": "ok", "checked": len(open_trades)}


# ── Per-Trade SL Logic ────────────────────────────────────────────────────────

def _process_trade(trade: dict, ltp: float) -> None:
    trade_id = trade["trade_id"]
    symbol = trade["symbol"]
    entry_price = float(trade["entry_price"])
    current_sl = float(trade["current_sl"])
    quantity = int(trade["quantity"])
    is_paper = _is_paper_trade()

    if is_paper:
        # ── Paper mode: simulate SL hit and trailing locally ──────────────────
        if ltp <= current_sl:
            logger.info("%s SL hit (paper): ltp=%.2f sl=%.2f", symbol, ltp, current_sl)
            exit_price = _place_market_sell(symbol, quantity)
            pnl = round((exit_price - entry_price) * quantity, 2)
            update_trade(trade_id, {
                "status": "sl_hit",
                "exit_price": exit_price,
                "pnl": pnl,
            })
            send_sl_hit(symbol, current_sl, exit_price, pnl)
            return

        price_rise_pct = ((ltp - entry_price) / entry_price) * 100
        new_sl = _calculate_trailing_sl(entry_price, current_sl, price_rise_pct)
        if new_sl > current_sl:
            logger.info("%s trailing SL (paper): %.2f → %.2f (rise=%.1f%%)",
                        symbol, current_sl, new_sl, price_rise_pct)
            update_trade(trade_id, {"current_sl": new_sl})
            send_sl_trailed(symbol, current_sl, new_sl)

    else:
        # ── Live mode: GTT OCO handles SL execution — we only update trailing SL
        # by modifying the GTT trigger values when SL should trail up.
        price_rise_pct = ((ltp - entry_price) / entry_price) * 100
        new_sl = _calculate_trailing_sl(entry_price, current_sl, price_rise_pct)
        if new_sl > current_sl:
            logger.info("%s trailing SL (live): %.2f → %.2f (rise=%.1f%%)",
                        symbol, current_sl, new_sl, price_rise_pct)
            gtt_ids = trade.get("gtt_ids") or {}
            tranches = trade.get("tranches") or {}
            ok, failed = _update_gtt_sls(symbol, gtt_ids, tranches, new_sl, ltp)
            if failed:
                send_error(f"GTT modify failed for {symbol} — Kite SL NOT updated. "
                           f"Failed GTTs: {failed}. Skipping DynamoDB update to avoid drift.")
            if ok and not failed:
                update_trade(trade_id, {"current_sl": new_sl})
                send_sl_trailed(symbol, current_sl, new_sl)


def _calculate_trailing_sl(entry_price: float, current_sl: float,
                            price_rise_pct: float) -> float:
    """
    Walk through TRAILING_SL_LEVELS and return the highest applicable new SL.
    Levels are evaluated from highest rise to lowest so we apply the best trail.
    """
    new_sl = current_sl
    for level in sorted(TRAILING_SL_LEVELS, key=lambda x: x["price_rise_pct"], reverse=True):
        if price_rise_pct >= level["price_rise_pct"]:
            candidate = round(entry_price * (1 + level["trail_to_pct"] / 100), 2)
            if candidate > new_sl:
                new_sl = candidate
            break
    return new_sl


# ── Helpers ───────────────────────────────────────────────────────────────────

def _reconcile_holdings(open_trades: list) -> None:
    """
    Detect positions manually closed in Kite that are still 'open' in DynamoDB.

    Fetches live holdings from Kite. If a symbol has 0 quantity in holdings
    (settled + unsettled T1), the position was fully exited outside the bot —
    either a manual sell or a GTT rejection followed by manual action.
    Marks the trade as 'closed' and sends a Telegram notification.
    """
    from shared.telegram import send_info
    try:
        holdings = invoke_kite("holdings")
        # quantity = settled shares, t1_quantity = unsettled (T+1, bought yesterday)
        held = {
            h["tradingsymbol"]: int(h.get("quantity", 0)) + int(h.get("t1_quantity", 0))
            for h in holdings
        }
    except Exception as e:
        logger.warning("Could not fetch holdings for reconciliation: %s", e)
        return

    # Same-day CNC buys are NOT yet in holdings — they appear in positions.
    # Include them so we don't false-positive a "manual close" on a stock
    # bought today that hasn't settled yet.
    try:
        positions = invoke_kite("positions")
        for pos in positions.get("day", []):
            symbol = pos.get("tradingsymbol", "")
            net_qty = int(pos.get("quantity", 0))
            if net_qty > 0:
                held[symbol] = held.get(symbol, 0) + net_qty
    except Exception as e:
        logger.warning("Could not fetch positions for reconciliation: %s", e)

    for trade in open_trades:
        symbol = trade["symbol"]
        qty_in_kite = held.get(symbol, 0)
        if qty_in_kite > 0:
            continue  # Still holding — nothing to reconcile

        # Symbol not in holdings at all or qty = 0 → manually closed
        trade_id = trade["trade_id"]
        entry_price = float(trade.get("entry_price", 0))
        qty = int(trade.get("quantity", 0))

        # Best-effort exit price from LTP
        try:
            ltp_data = invoke_kite("ltp", [f"NSE:{symbol}"])
            exit_price = float(ltp_data[f"NSE:{symbol}"]["last_price"])
        except Exception:
            exit_price = entry_price  # fallback: zero P&L rather than crashing

        pnl = round((exit_price - entry_price) * qty, 2)
        update_trade(trade_id, {
            "status": "closed",
            "exit_price": exit_price,
            "pnl": pnl,
        })
        # Fix #1: update capital to reflect realised P&L from manual close
        from shared.capital import get_capital, set_capital
        new_capital = round(get_capital() + pnl, 2)
        set_capital(new_capital)
        logger.info("%s: manual close detected — marking closed @ ₹%.2f pnl=%.2f capital=₹%.2f",
                    symbol, exit_price, pnl, new_capital)
        send_info(
            f"🔄 *{symbol}* manual close detected\n"
            f"Exit ≈ ₹{exit_price:.2f} | P&L: ₹{pnl:+.2f}\n"
            f"_(position reconciled with Kite holdings)_"
        )


def _check_gtt_executions(open_trades: list) -> None:
    """
    For each open trade, check if any GTT orders have been triggered/executed.
    If the SL GTT fired → mark trade as sl_hit and update capital.
    If a target GTT fired → mark that tranche as filled and update capital.

    Fix #2: A GTT status of 'triggered' only means Kite placed the limit order.
    The order may still be rejected (e.g. wrong tick size). We verify the order
    actually executed before marking anything in DynamoDB. If the order was
    rejected, we log a warning but do NOT mark the tranche as filled — the
    reconcile_holdings pass will catch the position if it was manually closed.
    """
    from shared.capital import get_capital, set_capital
    from shared.telegram import send_sl_hit, send_trade_exit
    try:
        gtts = {str(g["id"]): g for g in invoke_kite("get_gtts")}
    except Exception as e:
        logger.warning("Could not fetch GTTs: %s", e)
        return

    for trade in open_trades:
        trade_id = trade["trade_id"]
        symbol = trade["symbol"]
        entry_price = float(trade.get("entry_price", 0))
        gtt_ids = trade.get("gtt_ids") or {}
        tranches = trade.get("tranches") or {}

        for label, gtt_id in gtt_ids.items():
            gtt = gtts.get(str(gtt_id))
            if not gtt:
                continue
            status = gtt.get("status", "")
            if status != "triggered":
                continue

            tranche = tranches.get(label, {})
            qty = int(tranche.get("qty", 0))

            # Fix #2: verify the placed order actually executed, not just triggered
            orders = gtt.get("orders") or []
            executed_order = next(
                (o for o in orders if o.get("status") in ("COMPLETE", "complete")),
                None,
            )
            if not executed_order:
                # GTT triggered but order rejected/pending — skip DynamoDB update.
                # _reconcile_holdings will catch it if the position was manually closed.
                rejected = next(
                    (o for o in orders if o.get("status") in ("REJECTED", "rejected")),
                    None,
                )
                if rejected:
                    logger.warning(
                        "%s GTT %s (gtt=%s) triggered but order REJECTED: %s",
                        symbol, label, gtt_id, rejected.get("status_message", ""),
                    )
                else:
                    logger.info(
                        "%s GTT %s (gtt=%s) triggered, order not yet complete — will recheck",
                        symbol, label, gtt_id,
                    )
                continue

            exit_price = float(executed_order.get("average_price") or
                               executed_order.get("price") or
                               gtt.get("condition", {}).get("trigger_values", [entry_price])[0])

            # Determine which leg fired: SL (lower trigger) or target (upper)
            hard_sl = float(trade.get("current_sl", 0))
            trigger_values = gtt.get("condition", {}).get("trigger_values", [])
            triggered_at = float(gtt.get("condition", {}).get("triggered_at") or
                                 (trigger_values[0] if trigger_values else hard_sl))
            is_sl = triggered_at <= hard_sl

            pnl = round((exit_price - entry_price) * qty, 2)

            if is_sl:
                logger.info("%s GTT SL hit: gtt_id=%s exit=%.2f pnl=%.2f",
                            symbol, gtt_id, exit_price, pnl)
                update_trade(trade_id, {
                    "status": "sl_hit",
                    "exit_price": exit_price,
                    "pnl": pnl,
                })
                # Fix #1: update capital to reflect realised P&L
                new_capital = round(get_capital() + pnl, 2)
                set_capital(new_capital)
                logger.info("Capital updated after SL: ₹%.2f (pnl=%.2f)", new_capital, pnl)
                send_sl_hit(symbol, hard_sl, exit_price, pnl)
            else:
                logger.info("%s GTT target hit %s: gtt_id=%s exit=%.2f pnl=%.2f",
                            symbol, label, gtt_id, exit_price, pnl)
                tranche_num = int(label[1]) if label[1].isdigit() else 0
                update_trade(trade_id, {
                    f"tranches.{label}.status": "filled",
                    f"tranches.{label}.exit_price": exit_price,
                })
                # Fix #1: update capital to reflect partial realised P&L
                new_capital = round(get_capital() + pnl, 2)
                set_capital(new_capital)
                logger.info("Capital updated after %s exit: ₹%.2f (pnl=%.2f)",
                            label, new_capital, pnl)
                send_trade_exit(symbol, tranche_num, qty, exit_price, pnl)


def _update_gtt_sls(symbol: str, gtt_ids: dict, tranches: dict,
                    new_sl: float, last_price: float) -> tuple[list, list]:
    """
    Modify all active GTT OCO orders to update the SL trigger to new_sl.
    Only modifies tranches whose GTT still exists (status == pending).
    Returns (succeeded_labels, failed_labels).
    """
    succeeded = []
    failed = []
    for label, gtt_id in gtt_ids.items():
        tranche = tranches.get(label, {})
        if tranche.get("status") != "pending":
            continue
        target_price = float(tranche.get("target", 0))
        if not target_price or not gtt_id:
            continue
        try:
            trigger_id = _parse_gtt_id(gtt_id)
            sl_limit = round(round(new_sl * 0.98 / 0.10) * 0.10, 2)
            tgt_tick  = round(round(target_price / 0.10) * 0.10, 2)
            sl_tick   = round(round(new_sl / 0.10) * 0.10, 2)
            invoke_kite(
                "modify_gtt",
                trigger_id=trigger_id,
                trigger_type="two-leg",
                tradingsymbol=symbol,
                exchange="NSE",
                trigger_values=[sl_tick, tgt_tick],
                last_price=round(round(last_price / 0.10) * 0.10, 2),
                orders=[
                    {
                        "exchange": "NSE",
                        "tradingsymbol": symbol,
                        "transaction_type": "SELL",
                        "quantity": int(tranche.get("qty", 1)),
                        "product": "CNC",
                        "order_type": "LIMIT",
                        "price": sl_limit,
                    },
                    {
                        "exchange": "NSE",
                        "tradingsymbol": symbol,
                        "transaction_type": "SELL",
                        "quantity": int(tranche.get("qty", 1)),
                        "product": "CNC",
                        "order_type": "LIMIT",
                        "price": tgt_tick,
                    },
                ],
            )
            logger.info("GTT SL updated %s %s: new_sl=%.2f trigger_id=%s",
                        symbol, label, new_sl, trigger_id)
            succeeded.append(label)
        except Exception as e:
            if "already triggered" in str(e).lower():
                # GTT already fired between runs — not a real error.
                # _check_gtt_executions will detect it on the next cycle.
                logger.info("GTT %s %s (gtt=%s) already triggered — skipping modify",
                            symbol, label, gtt_id)
                succeeded.append(label)
            else:
                logger.error("GTT modify failed %s %s gtt_id=%s: %s",
                             symbol, label, gtt_id, e)
                failed.append(f"{label}(gtt={gtt_id}): {e}")
    return succeeded, failed


def _get_ltps(symbols: list) -> dict:
    """Bulk fetch LTP for all symbols. Returns {symbol: ltp}."""
    try:
        nse_symbols = [f"NSE:{s}" for s in symbols]
        quotes = invoke_kite("ltp", nse_symbols)
        return {
            s: quotes[f"NSE:{s}"]["last_price"]
            for s in symbols
            if f"NSE:{s}" in quotes
        }
    except Exception as e:
        logger.error("LTP fetch error: %s", e)
        return {}


def _place_market_sell(symbol: str, qty: int) -> float:
    """Place a market sell order and return the approximate exit price."""
    if _is_paper_trade():
        # Simulate exit at current LTP (already known to be at/below SL)
        ltp_map = _get_ltps([symbol])
        price = ltp_map.get(symbol, 0.0)
        logger.info("[PAPER] SELL %s qty=%d @ ₹%.2f", symbol, qty, price)
        return price

    invoke_kite(
        "place_order",
        variety="regular",
        exchange="NSE",
        tradingsymbol=symbol,
        transaction_type="SELL",
        quantity=qty,
        product="CNC",
        order_type="MARKET",
    )
    # Return the LTP as best available exit price
    ltp_map = _get_ltps([symbol])
    return ltp_map.get(symbol, 0.0)
