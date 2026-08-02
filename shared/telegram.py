"""
telegram.py — Send formatted notifications to Telegram.
Reads bot_token and chat_id from AWS Secrets Manager.
"""
import json
import logging

import boto3
import requests
from botocore.exceptions import ClientError

from config.settings import REGION, SECRET_TELEGRAM

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

_TELEGRAM_API = "https://api.telegram.org/bot{token}/sendMessage"
_creds_cache: dict | None = None


def _get_creds() -> dict:
    global _creds_cache
    if _creds_cache:
        return _creds_cache
    client = boto3.client("secretsmanager", region_name=REGION)
    try:
        resp = client.get_secret_value(SecretId=SECRET_TELEGRAM)
        _creds_cache = json.loads(resp["SecretString"])
        return _creds_cache
    except ClientError as e:
        logger.error("Could not fetch Telegram secret: %s", e)
        raise


def _send(text: str, target_chat_id: str | None = None) -> None:
    """Post a message to the configured Telegram chat(s)."""
    creds = _get_creds()
    url = _TELEGRAM_API.format(token=creds["bot_token"])

    if target_chat_id:
        chat_ids = [target_chat_id]
    else:
        raw_ids = str(creds.get("chat_id", ""))
        chat_ids = [c.strip() for c in raw_ids.split(",") if c.strip()]

    for cid in chat_ids:
        payload = {
            "chat_id": cid,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        try:
            resp = requests.post(url, json=payload, timeout=10)
            if not resp.ok:
                logger.error("Telegram send failed for chat_id %s: %s | body: %s", cid, resp.status_code, resp.text)
        except requests.RequestException as e:
            logger.error("Error posting to Telegram for chat_id %s: %s", cid, e)


def send_message(text: str, target_chat_id: str | None = None) -> None:
    _send(text, target_chat_id=target_chat_id)


def send_info(text: str, target_chat_id: str | None = None) -> None:
    _send(f"ℹ️ <b>SwingBot Info</b>\n\n{text}", target_chat_id=target_chat_id)


def send_success(text: str, target_chat_id: str | None = None) -> None:
    _send(f"✅ <b>SwingBot Success</b>\n\n{text}", target_chat_id=target_chat_id)


def send_warning(text: str, target_chat_id: str | None = None) -> None:
    _send(f"⚠️ <b>SwingBot Warning</b>\n\n{text}", target_chat_id=target_chat_id)


def send_error(text: str, target_chat_id: str | None = None) -> None:
    _send(f"🚨 <b>SwingBot ERROR</b>\n\n{text}", target_chat_id=target_chat_id)


# ── Message Formatters ────────────────────────────────────────────────────────

def send_scan_results(results: list) -> None:
    """Send top-5 scan picks with which signals fired."""
    if not results:
        _send("📊 <b>SwingBot Scan</b>\nNo qualifying stocks found today.")
        return

    lines = ["📊 <b>SwingBot Morning Scan — Top Picks</b>\n"]
    for i, r in enumerate(results[:5], 1):
        signals = " ".join(r.get("signals") or []) or "—"
        rsi_val = r.get("rsi")
        rsi_str = f"{rsi_val:.1f}" if rsi_val is not None else "N/A"
        lines.append(
            f"{i}. <b>{r['symbol']}</b>  Score: <b>{r['score']}/100</b>\n"
            f"   ₹{r.get('price', 0):.2f}  RSI: {rsi_str}  Signals: {signals}"
        )
    _send("\n".join(lines))


def send_trade_entry(symbol: str, entry_price: float, qty: int,
                     t1: float, t2: float, t3: float, sl: float,
                     capital: float = 0.0) -> None:
    deployed = round(entry_price * qty, 2)
    pct_of_capital = round((deployed / capital * 100), 1) if capital else 0.0
    msg = (
        f"🟢 <b>Trade Entered: {symbol}</b>\n"
        f"Entry: ₹{entry_price:.2f}  |  Qty: {qty}\n"
        f"Deployed: ₹{deployed:,.2f} ({pct_of_capital}% of capital)\n"
        f"🎯 T1: ₹{t1:.2f} (+5%)  T2: ₹{t2:.2f} (+8%)  T3: ₹{t3:.2f} (+12%)\n"
        f"🛑 Stop Loss: ₹{sl:.2f} (-3%)"
    )
    _send(msg)


def send_trade_exit(symbol: str, tranche: int, qty: int,
                    exit_price: float, pnl: float) -> None:
    emoji = "✅" if pnl >= 0 else "❌"
    msg = (
        f"{emoji} <b>Tranche {tranche} Exit: {symbol}</b>\n"
        f"Sold {qty} shares @ ₹{exit_price:.2f}\n"
        f"P&amp;L: ₹{pnl:+.2f}"
    )
    _send(msg)


def send_sl_hit(symbol: str, sl_price: float, exit_price: float, pnl: float) -> None:
    msg = (
        f"🛑 <b>Stop Loss Hit: {symbol}</b>\n"
        f"SL triggered @ ₹{sl_price:.2f}  |  Exit @ ₹{exit_price:.2f}\n"
        f"Loss: ₹{pnl:.2f}"
    )
    _send(msg)


def send_sl_trailed(symbol: str, old_sl: float, new_sl: float) -> None:
    msg = (
        f"📈 <b>Trailing SL Updated: {symbol}</b>\n"
        f"SL moved: ₹{old_sl:.2f} → ₹{new_sl:.2f}"
    )
    _send(msg)


def send_daily_report(date: str, trades_opened: int, trades_closed: int,
                      total_pnl: float, wins: int, losses: int,
                      capital: float, available_capital: float = None,
                      paper_pnl: float = 0.0, paper_trades: int = 0,
                      live_pnl: float = 0.0, live_trades: int = 0) -> None:
    emoji = "📈" if total_pnl >= 0 else "📉"
    lines = [
        f"{emoji} <b>SwingBot Daily Report — {date}</b>",
        f"Trades Opened: {trades_opened}  |  Closed: {trades_closed}",
        f"Wins: {wins}  |  Losses: {losses}",
        f"Total P&amp;L: ₹{total_pnl:+.2f}",
    ]
    if paper_trades > 0 and live_trades > 0:
        # Mixed session — show breakdown
        lines.append(f"  📝 Paper: ₹{paper_pnl:+.2f} ({paper_trades} trades)")
        lines.append(f"  💰 Live:  ₹{live_pnl:+.2f} ({live_trades} trades)")
    elif paper_trades > 0:
        lines.append("  📝 <i>Paper trade session</i>")
    else:
        lines.append("  💰 <i>Live trade session</i>")
    if available_capital is not None:
        lines.append(f"Kite available: ₹{available_capital:,.2f}  |  Capital base: ₹{capital:,.2f}")
    else:
        lines.append(f"Capital base: ₹{capital:,.2f}")
    _send("\n".join(lines))


def send_status(open_trades: list) -> None:
    if not open_trades:
        _send("📋 <b>Status</b>\nNo open positions.")
        return
    lines = ["📋 <b>Open Positions</b>\n"]
    for t in open_trades:
        lines.append(
            f"• <b>{t['symbol']}</b>  Entry: ₹{t['entry_price']:.2f}  "
            f"SL: ₹{t['current_sl']:.2f}  Qty: {t['quantity']}"
        )
    _send("\n".join(lines))


def send_morning_positions(open_trades: list, ltp_map: dict) -> None:
    """Morning summary of all open swing positions with unrealised P&L."""
    if not open_trades:
        return  # nothing to show
    lines = ["🌅 <b>Open Positions — Morning Update</b>\n"]
    total_unrealised = 0.0
    for t in open_trades:
        symbol = t["symbol"]
        entry = float(t.get("entry_price", 0))
        qty = int(t.get("quantity", 0))
        sl = float(t.get("current_sl", 0))
        ltp = ltp_map.get(symbol, 0.0)
        unrealised = round((ltp - entry) * qty, 2) if ltp else 0.0
        total_unrealised += unrealised
        chg_pct = round(((ltp - entry) / entry) * 100, 2) if entry else 0.0
        emoji = "📈" if unrealised >= 0 else "📉"
        lines.append(
            f"{emoji} <b>{symbol}</b>  Qty: {qty}\n"
            f"   Entry: ₹{entry:.2f}  LTP: ₹{ltp:.2f} ({chg_pct:+.2f}%)\n"
            f"   SL: ₹{sl:.2f}  Unrealised: ₹{unrealised:+,.2f}"
        )
    lines.append(f"\nTotal Unrealised: ₹{total_unrealised:+,.2f}")
    _send("\n".join(lines))


def send_error(message: str) -> None:
    _send(f"⚠️ <b>SwingBot Error</b>\n{message}")


def send_info(message: str) -> None:
    _send(f"ℹ️ {message}")
