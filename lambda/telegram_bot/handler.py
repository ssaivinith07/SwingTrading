"""
lambda/telegram_bot/handler.py — Telegram webhook handler Lambda.
Processes commands: /capital, /status, /pause, /resume, /exit, /report, /scan, /settings
"""
import json
import logging
from datetime import datetime, timedelta, timezone

from config.settings import (
    INITIAL_CAPITAL,
    MAX_POSITIONS as _MAX_POSITIONS_DEFAULT,
    PAPER_TRADE as _PAPER_TRADE_DEFAULT,
    RISK_PER_TRADE_PCT as _RISK_PCT_DEFAULT,
)


def _is_paper_trade() -> bool:
    v = get_setting("paper_trade")
    return _PAPER_TRADE_DEFAULT if v is None else bool(v)


def _max_positions() -> int:
    v = get_setting("max_positions")
    return _MAX_POSITIONS_DEFAULT if v is None else int(v)


def _risk_pct() -> float:
    v = get_setting("risk_pct")
    return _RISK_PCT_DEFAULT if v is None else float(v)
from shared.capital import get_capital, set_capital
from shared.dynamo import (
    get_setting,
    get_trades_for_today,
    put_setting,
    scan_all_closed_trades,
    scan_open_trades,
    update_trade,
)
from shared.kite_proxy_client import invoke_kite
from shared.telegram import (
    _get_creds,
    send_daily_report,
    send_error,
    send_info,
    send_scan_results,
    send_status,
)

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

IST = timezone(timedelta(hours=5, minutes=30))


def handler(event, context):
    """
    Entry point for both Telegram webhook and EventBridge scheduled triggers.
    """
    # ── EventBridge scheduled trigger (daily report) ──────────────────────
    if isinstance(event, dict) and event.get("source") == "daily_report":
        _cmd_report()
        return {"statusCode": 200, "body": "OK"}

    try:
        body = json.loads(event.get("body", "{}"))
    except (json.JSONDecodeError, TypeError):
        logger.warning("Invalid request body")
        return {"statusCode": 400, "body": "Bad Request"}

    # ── Deduplicate Telegram retries via update_id ─────────────────────────
    # Telegram resends the same update if webhook doesn't respond within ~5s.
    # Long commands (/retrade, /scan) exceed this — dedup prevents loops.
    update_id = body.get("update_id")
    if update_id is not None:
        last_seen = get_setting("last_update_id")
        if last_seen is not None and int(update_id) <= int(last_seen):
            logger.info("Duplicate update_id=%s ignored", update_id)
            return {"statusCode": 200, "body": "OK"}
        put_setting("last_update_id", int(update_id))

    message = body.get("message", {})
    text: str = message.get("text", "").strip()
    chat_id = str(message.get("chat", {}).get("id", ""))

    if not text:
        return {"statusCode": 200, "body": "OK"}

    # ── Auth: allow any configured owner chat_id in comma-separated list ───
    try:
        allowed_chat_ids = [c.strip() for c in str(_get_creds().get("chat_id", "")).split(",") if c.strip()]
    except Exception:
        allowed_chat_ids = []

    if not allowed_chat_ids or chat_id not in allowed_chat_ids:
        logger.warning("Unauthorized access attempt from chat_id=%s", chat_id)
        return {"statusCode": 200, "body": "OK"}
    # ───────────────────────────────────────────────────────────────────────


    logger.info("Telegram command received: %s", text)

    parts = text.split()
    cmd = parts[0].lower()

    try:
        if cmd == "/capital" and len(parts) == 2:
            _cmd_capital(float(parts[1]))
        elif cmd == "/status":
            _cmd_status()
        elif cmd == "/positions":
            _cmd_status()  # same as status — shows open positions
        elif cmd == "/pnl":
            _cmd_pnl()
        elif cmd == "/stats":
            _cmd_stats()
        elif cmd == "/pause":
            _cmd_pause()
        elif cmd == "/resume":
            _cmd_resume()
        elif cmd == "/exit" and len(parts) == 2:
            _cmd_exit(parts[1].upper())
        elif cmd == "/report":
            _cmd_report()
        elif cmd == "/scan":
            _cmd_scan()
        elif cmd == "/retrade":
            _cmd_retrade()
        elif cmd == "/settings":
            _cmd_settings()
        elif cmd == "/set" and len(parts) >= 3:
            _cmd_set(parts[1].lower(), parts[2].lower())
        elif cmd == "/healthcheck":
            _cmd_healthcheck()
        elif cmd == "/myip":
            _cmd_myip()
        else:
            send_info(
                "📖 <b>SwingBot Commands</b>\n\n"
                "<b>Info</b>\n"
                "/status — Bot status and open positions\n"
                "/positions — All open positions\n"
                "/pnl — Today's P&amp;L summary\n"
                "/stats — All-time P&amp;L (paper + live)\n"
                "/settings — Current trading settings\n"
                "/report — Today's full P&amp;L report\n\n"
                "<b>Actions</b>\n"
                "/scan — Manually trigger stock scanner\n"
                "/retrade — Re-scan + re-run trader (use after /exit)\n"
                "/pause — Pause trading (no new entries)\n"
                "/resume — Resume trading\n"
                "/exit SYMBOL — Force exit a position\n\n"
                "<b>Config</b>\n"
                "/capital AMT — Set trading capital\n"
                "/set paper on|off — Toggle paper trade\n"
                "/set bot on|off — Master enable/disable\n"
                "/set maxpos N — Max simultaneous positions\n"
                "/set risk N — Risk % per trade\n"
                "/set maxprice N — Max stock price filter\n\n"
                "<b>System</b>\n"
                "/healthcheck — Pre-market health check\n"
                "/myip — Lambda's current outbound IP (for Kite whitelist)"
            )
    except Exception as e:
        msg = f"Command handler error ({cmd}): {e}"
        logger.error(msg)
        send_error(msg)

    return {"statusCode": 200, "body": "OK"}


# ── Command Handlers ──────────────────────────────────────────────────────────

def _cmd_capital(amount: float) -> None:
    if amount < 100:
        send_info("⚠️ Capital must be at least ₹100.")
        return
    set_capital(amount)
    send_info(f"✅ Capital updated to ₹{amount:,.2f}")


def _cmd_status() -> None:
    open_trades = scan_open_trades()
    symbols = [t["symbol"] for t in open_trades]

    # Enrich with current LTP (with 1 retry attempt on failure)
    if symbols:
        max_retries = 1
        for attempt in range(1 + max_retries):
            try:
                nse_symbols = [f"NSE:{s}" for s in symbols]
                quotes = invoke_kite("ltp", nse_symbols)
                for t in open_trades:
                    ltp = quotes.get(f"NSE:{t['symbol']}", {}).get("last_price", 0.0)
                    t["ltp"] = ltp
                    ep = float(t["entry_price"])
                    t["pnl_pct"] = round(((ltp - ep) / ep) * 100, 2) if ep > 0 else 0.0
                break  # Succeeded, exit retry loop
            except Exception as e:
                logger.warning("Could not fetch LTP for status (attempt %d/%d): %s", attempt + 1, 1 + max_retries, e)
                if attempt < max_retries:
                    import time
                    time.sleep(1)

    send_status(open_trades)


def _cmd_pause() -> None:
    put_setting("is_paused", True)
    send_info("⏸ Bot paused. No new trades will be entered.")


def _cmd_resume() -> None:
    put_setting("is_paused", False)
    send_info("▶️ Bot resumed. Scanning and trading active.")


def _cmd_set(key: str, value: str) -> None:
    if key == "bot":
        if value not in ("on", "off"):
            send_info("Usage: /set bot on|off")
            return
        enabled = value == "on"
        put_setting("bot_enabled", enabled)
        if enabled:
            send_info("✅ Bot ENABLED — scanner, trader and SL tracker will run on schedule.")
        else:
            send_info(
                "🔴 Bot DISABLED — scanner, trader, SL tracker will exit immediately when triggered.\n"
                "AWS costs reduced to near-zero.\n"
                "Send /set bot on to re-enable."
            )
    elif key == "paper":
        if value not in ("on", "off"):
            send_info("Usage: /set paper on|off")
            return
        enabled = value == "on"
        put_setting("paper_trade", enabled)
        send_info(f"✅ Paper trade {'enabled' if enabled else 'DISABLED — live orders will be placed'}.")
    elif key == "maxpos":
        try:
            n = int(value)
            if n < 1 or n > 20:
                raise ValueError
        except ValueError:
            send_info("Usage: /set maxpos 1-20")
            return
        put_setting("max_positions", n)
        send_info(f"✅ Max positions set to {n}.")
    elif key == "risk":
        try:
            r = float(value)
            if r <= 0 or r > 10:
                raise ValueError
        except ValueError:
            send_info("Usage: /set risk 0.1-10 (percent per trade)")
            return
        put_setting("risk_pct", r)
        send_info(f"✅ Risk per trade set to {r}%.")
    elif key == "maxprice":
        try:
            p = float(value)
            if p < 100:
                raise ValueError
        except ValueError:
            send_info("Usage: /set maxprice N (minimum 100, e.g. /set maxprice 2000)")
            return
        put_setting("max_stock_price", p)
        send_info(f"✅ Max stock price set to ₹{p:,.0f} — stocks above this will be skipped.")
    else:
        send_info("Unknown setting. Options: paper, maxpos, risk, maxprice")


def _cmd_pnl() -> None:
    """Show today's closed-trade P&L summary."""
    trades = get_trades_for_today()
    closed = [t for t in trades if t.get("status") in ("closed", "sl_hit")]
    open_trades = [t for t in trades if t.get("status") == "open"]

    if not closed and not open_trades:
        send_info("📊 No trades today yet.")
        return

    paper_closed = [t for t in closed if t.get("paper_trade") is True]
    live_closed  = [t for t in closed if t.get("paper_trade") is not True]

    total_pnl = sum(float(t.get("pnl", 0)) for t in closed)
    paper_pnl = sum(float(t.get("pnl", 0)) for t in paper_closed)
    live_pnl  = sum(float(t.get("pnl", 0)) for t in live_closed)
    wins   = sum(1 for t in closed if float(t.get("pnl", 0)) > 0)
    losses = len(closed) - wins
    capital = get_capital()
    pnl_pct = (total_pnl / capital * 100) if capital else 0
    from shared.capital import get_available_capital
    available = get_available_capital()

    lines = [f"📊 <b>Today's P&L</b>"]
    if closed:
        lines.append(f"Closed trades: {len(closed)} (✅{wins} / ❌{losses})")
        lines.append(f"Realised P&L: ₹{total_pnl:+,.2f} ({pnl_pct:+.2f}%)")
        if paper_closed and live_closed:
            lines.append(f"  📝 Paper: ₹{paper_pnl:+,.2f} ({len(paper_closed)} trades)")
            lines.append(f"  💰 Live:  ₹{live_pnl:+,.2f} ({len(live_closed)} trades)")
        elif paper_closed:
            lines.append("  📝 <i>Paper trade session</i>")
        else:
            lines.append("  💰 <i>Live trade session</i>")
    if open_trades:
        lines.append(f"Open positions: {len(open_trades)}")
    lines.append(f"Kite available: ₹{available:,.2f}")
    lines.append(f"Capital base: ₹{capital:,.2f}")
    from shared.telegram import _send
    _send("\n".join(lines))


def _cmd_exit(symbol: str) -> None:
    open_trades = scan_open_trades()
    target = [t for t in open_trades if t["symbol"] == symbol]
    if not target:
        send_info(f"No open position found for {symbol}.")
        return

    # Fetch current LTP to calculate actual P&L
    try:
        quotes = invoke_kite("ltp", [f"NSE:{symbol}"])
        ltp = quotes.get(f"NSE:{symbol}", {}).get("last_price", 0.0)
    except Exception:
        ltp = 0.0

    for trade in target:
        qty = int(trade["quantity"])
        entry_price = float(trade.get("entry_price", 0))
        exit_price = ltp

        if _is_paper_trade():
            logger.info("[PAPER] Force exit %s qty=%d @ ₹%.2f", symbol, qty, exit_price)
        else:
            try:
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
            except Exception as e:
                send_error(f"Force exit failed for {symbol}: {e}")
                return

        pnl = round((exit_price - entry_price) * qty, 2) if exit_price and entry_price else 0.0
        pnl_pct = round((pnl / (entry_price * qty)) * 100, 2) if entry_price and qty else 0.0
        update_trade(trade["trade_id"], {
            "status": "closed",
            "exit_price": exit_price,
            "pnl": pnl,
        })
        pnl_str = f"₹{pnl:+,.2f} ({pnl_pct:+.2f}%)" if exit_price else "P&L unavailable"
        send_info(f"✅ Force exit for {symbol} {qty} shares @ ₹{exit_price:,.2f}\n{pnl_str}")


def _cmd_report() -> None:
    today = datetime.now(IST).strftime("%Y-%m-%d")
    trades = get_trades_for_today()
    closed = [t for t in trades if t.get("status") in ("closed", "sl_hit")]
    opened = [t for t in trades if t.get("status") == "open"]

    paper_closed = [t for t in closed if t.get("paper_trade") is True]
    live_closed  = [t for t in closed if t.get("paper_trade") is not True]

    total_pnl  = sum(float(t.get("pnl", 0)) for t in closed)
    paper_pnl  = sum(float(t.get("pnl", 0)) for t in paper_closed)
    live_pnl   = sum(float(t.get("pnl", 0)) for t in live_closed)
    wins   = sum(1 for t in closed if float(t.get("pnl", 0)) > 0)
    losses = len(closed) - wins
    capital = get_capital()
    from shared.capital import get_available_capital
    available = get_available_capital()

    send_daily_report(
        date=today,
        trades_opened=len(opened) + len(closed),
        trades_closed=len(closed),
        total_pnl=total_pnl,
        wins=wins,
        losses=losses,
        capital=capital,
        available_capital=available,
        paper_pnl=paper_pnl,
        paper_trades=len(paper_closed),
        live_pnl=live_pnl,
        live_trades=len(live_closed),
    )


def _cmd_scan() -> None:
    """Manually trigger the scanner Lambda inline (same process)."""
    send_info("🔍 Manual scan triggered...")
    try:
        import importlib
        scanner_module = importlib.import_module("lambda.scanner.handler")
        scanner_module.handler({}, None)
    except Exception as e:
        send_error(f"Manual scan error: {e}")


def _cmd_retrade() -> None:
    """Re-scan + re-run trader asynchronously — returns immediately so Telegram never retries."""
    import boto3
    from shared.dynamo import scan_open_trades as _open
    from shared.capital import get_available_capital
    from config.settings import REGION

    available = get_available_capital()
    open_count = len(_open())
    send_info(
        f"🔄 Retrade triggered — scanner + trader running in background...\n"
        f"Open positions: {open_count}  |  Available capital: ₹{available:,.2f}\n"
        f"You'll get a trade alert if any new positions are opened."
    )
    # Invoke scanner then trader asynchronously (InvocationType=Event).
    # Lambda returns immediately — no timeout, no Telegram retry loop.
    lm = boto3.client("lambda", region_name=REGION)
    try:
        lm.invoke(
            FunctionName="swingbot-scanner",
            InvocationType="Event",  # async — fire and forget
            Payload=b'{"suppress_positions": true}',
        )
        lm.invoke(
            FunctionName="swingbot-trader",
            InvocationType="Event",  # async — fire and forget
            Payload=b'{}',
        )
    except Exception as e:
        send_error(f"Retrade invoke error: {e}")


def _cmd_login() -> None:
    """Manually trigger Kite auto login Lambda in background."""
    import boto3
    from config.settings import REGION
    send_info("🔑 Triggering manual Kite login...")
    try:
        lm = boto3.client("lambda", region_name=REGION)
        lm.invoke(
            FunctionName="swingbot-kite-login",
            InvocationType="Event",
            Payload=b"{}",
        )
    except Exception as e:
        send_error(f"Login invoke error: {e}")


def _cmd_healthcheck() -> None:
    """Run pre-market health checks and report results to Telegram."""
    import boto3
    import requests as _requests
    from config.settings import (
        TABLE_SCAN_RESULTS, TABLE_SETTINGS, TABLE_TRADES,
        SECRET_KITE, SECRET_TELEGRAM,
    )

    lines = ["🔧 <b>SwingBot Health Check</b>\n"]
    failures = []

    import html as _html

    def _ok(label, detail=""):
        safe = _html.escape(str(detail)) if detail else ""
        lines.append(f"✅ {label}" + (f" — {safe}" if safe else ""))

    def _fail(label, detail=""):
        safe = _html.escape(str(detail)) if detail else ""
        lines.append(f"❌ {label}" + (f" — {safe}" if safe else ""))
        failures.append(label)

    def _warn(label, detail=""):
        safe = _html.escape(str(detail)) if detail else ""
        lines.append(f"⚠️ {label}" + (f" — {safe}" if safe else ""))

    # 1. AWS connectivity
    try:
        sts = boto3.client("sts", region_name="ap-south-1")
        identity = sts.get_caller_identity()
        _ok("AWS credentials", f"Account {identity['Account']}")
    except Exception as e:
        _fail("AWS credentials", str(e))

    # 2. Secrets Manager
    sm = boto3.client("secretsmanager", region_name="ap-south-1")
    for secret_id, keys in [
        (SECRET_TELEGRAM, ["bot_token", "chat_id"]),
        (SECRET_KITE, ["api_key", "api_secret", "access_token"]),
    ]:
        try:
            import json as _json
            data = _json.loads(sm.get_secret_value(SecretId=secret_id)["SecretString"])
            missing = [k for k in keys if not data.get(k)]
            if missing:
                _fail(f"Secret {secret_id}", f"Empty keys: {missing}")
            elif secret_id == SECRET_KITE and not data.get("access_token"):
                _warn(f"Secret {secret_id}", "access_token empty — run kite_login.py!")
            else:
                _ok(f"Secret {secret_id}")
        except Exception as e:
            _fail(f"Secret {secret_id}", str(e))

    # 3. Kite access_token
    try:
        profile = invoke_kite("profile")
        _ok("Kite token valid", f"{profile.get('user_name')} ({profile.get('user_id')})")
    except Exception as e:
        _fail("Kite token", str(e))

    # 4. DynamoDB tables
    ddb = boto3.client("dynamodb", region_name="ap-south-1")
    for tbl in [TABLE_SETTINGS, TABLE_TRADES, TABLE_SCAN_RESULTS]:
        try:
            status = ddb.describe_table(TableName=tbl)["Table"]["TableStatus"]
            (_ok if status == "ACTIVE" else _fail)(f"Table {tbl}", status)
        except Exception as e:
            _fail(f"Table {tbl}", str(e))

    # 5. Bot settings sanity
    bot_enabled = get_setting("bot_enabled")
    is_paused   = get_setting("is_paused")
    paper_trade = get_setting("paper_trade")
    capital     = get_setting("capital")
    if bot_enabled is False:
        _warn("bot_enabled", "FALSE — send /set bot on before market open")
    else:
        _ok("bot_enabled", "enabled")
    if is_paused is True:
        _warn("is_paused", "TRUE — send /resume if you want trading today")
    else:
        _ok("is_paused", "not paused")
    _ok("paper_trade", str(paper_trade if paper_trade is not None else "True (default)"))
    _ok("capital", f"₹{float(capital):,.2f}" if capital else "not set")

    # 6. Lambda functions
    lm = boto3.client("lambda", region_name="ap-south-1")
    for fn in ["swingbot-scanner", "swingbot-trader", "swingbot-sl-tracker",
               "swingbot-telegram-bot", "swingbot-daily-report"]:
        try:
            state = lm.get_function_configuration(FunctionName=fn).get("State", "?")
            (_ok if state == "Active" else _fail)(f"Lambda {fn}", state)
        except Exception as e:
            _fail(f"Lambda {fn}", str(e))

    # 7. EventBridge rules
    eb = boto3.client("events", region_name="ap-south-1")
    prefixes = [
        "swingbot-stack-ScannerFunctionMorningSchedule",
        "swingbot-stack-TraderFunctionTradeSchedule",
        "swingbot-stack-SLTrackerFunctionSLPreMarketSchedule",
        "swingbot-stack-SLTrackerFunctionSLSchedule",
        "swingbot-stack-DailyReportFunctionDailyReportSchedu",
    ]
    try:
        all_rules = {r["Name"]: r["State"] for r in eb.list_rules().get("Rules", [])}
        for prefix in prefixes:
            short = prefix.split("FunctionMorningSchedule")[0].split("Function")[-1].split("Schedule")[0] or prefix.split("-")[3]
            matched = next((name for name in all_rules if name.startswith(prefix)), None)
            if matched:
                state = all_rules[matched]
                (_ok if state == "ENABLED" else _warn)(f"EventBridge {prefix.split('-')[2]}", state)
            else:
                _warn(f"EventBridge {prefix.split('-')[2]}", "rule not found")
    except Exception as e:
        _warn("EventBridge rules", _html.escape(str(e)))

    # Summary
    lines.append("")
    if failures:
        lines.append(f"🚨 <b>{len(failures)} check(s) FAILED:</b> {', '.join(failures)}")
    else:
        lines.append("✅ <b>All checks passed — ready for market open!</b>")

    from shared.telegram import _send
    _send("\n".join(lines))


def _cmd_stats() -> None:
    """All-time P&L summary across all paper and live trades."""
    all_closed = scan_all_closed_trades()
    open_trades = scan_open_trades()

    if not all_closed and not open_trades:
        send_info("📈 No trades recorded yet.")
        return

    paper_closed = [t for t in all_closed if t.get("paper_trade") is True]
    live_closed  = [t for t in all_closed if t.get("paper_trade") is not True]

    def _stats_block(trades: list, label: str) -> list:
        if not trades:
            return [f"{label}: No trades yet"]
        pnl      = sum(float(t.get("pnl", 0)) for t in trades)
        wins     = sum(1 for t in trades if float(t.get("pnl", 0)) > 0)
        losses   = len(trades) - wins
        win_rate = round(wins / len(trades) * 100, 1) if trades else 0
        best     = max(trades, key=lambda t: float(t.get("pnl", 0)))
        worst    = min(trades, key=lambda t: float(t.get("pnl", 0)))
        capital  = get_capital()
        pnl_pct  = round(pnl / capital * 100, 2) if capital else 0
        lines = [
            f"<b>{label}</b>",
            f"Trades: {len(trades)}  (✅{wins} W / ❌{losses} L  —  {win_rate}% win rate)",
            f"Realised P&amp;L: ₹{pnl:+,.2f} ({pnl_pct:+.2f}% of capital)",
            f"Best:  {best['symbol']} ₹{float(best.get('pnl',0)):+,.2f}",
            f"Worst: {worst['symbol']} ₹{float(worst.get('pnl',0)):+,.2f}",
        ]
        return lines

    lines = ["📈 <b>SwingBot — All-Time Stats</b>\n"]

    if all_closed:
        total_pnl  = sum(float(t.get("pnl", 0)) for t in all_closed)
        total_wins = sum(1 for t in all_closed if float(t.get("pnl", 0)) > 0)
        capital    = get_capital()
        total_pct  = round(total_pnl / capital * 100, 2) if capital else 0
        win_rate   = round(total_wins / len(all_closed) * 100, 1)
        lines.append(
            f"<b>Overall ({len(all_closed)} trades)</b>\n"
            f"Realised P&amp;L: ₹{total_pnl:+,.2f} ({total_pct:+.2f}%)  |  Win rate: {win_rate}%"
        )
        lines.append("")

    if paper_closed:
        lines.extend(_stats_block(paper_closed, "📝 Paper Trades"))
        lines.append("")

    if live_closed:
        lines.extend(_stats_block(live_closed, "💰 Live Trades"))
        lines.append("")

    if open_trades:
        lines.append(f"📂 Open positions: {len(open_trades)} (unrealised P&amp;L — use /positions)")

    from shared.telegram import _send
    _send("\n".join(lines))


def _cmd_myip() -> None:
    """Fetch and report the kite_proxy Lambda's current outbound public IP."""
    try:
        result = invoke_kite("__myip__")
        ip = result.get("ip", "unknown")
        send_info(
            f"🌐 <b>Kite Proxy Outbound IP</b>\n"
            f"<code>{ip}</code>\n\n"
            f"This is the IP that contacts Kite. Add it in:\n"
            f"Kite Developer Console → Your App → Edit → Allowed IPs\n\n"
            f"⚠️ May change on proxy cold start (rare). Re-run /myip if you get IP errors."
        )
    except Exception as e:
        send_error(f"Could not fetch proxy IP: {e}")


def _cmd_settings() -> None:
    capital = get_capital()
    from shared.capital import get_available_capital
    available = get_available_capital()
    is_paused = get_setting("is_paused") or False
    bot_enabled = get_setting("bot_enabled")
    bot_enabled = True if bot_enabled is None else bool(bot_enabled)
    max_price_val = get_setting("max_stock_price")
    from config.settings import MAX_STOCK_PRICE as _MAX_STOCK_PRICE_DEFAULT, STRATEGIES_ENABLED, MAX_POSITIONS_PER_STRATEGY
    max_price = float(max_price_val) if max_price_val is not None else float(_MAX_STOCK_PRICE_DEFAULT)
    msg = (
        f"⚙️ <b>Bot Settings</b>\n"
        f"Bot Enabled: {'✅ YES' if bot_enabled else '🔴 NO (cost-cutter active)'}\n"
        f"Active Strategies: {', '.join(STRATEGIES_ENABLED)}\n"
        f"Max Pos / Strategy: {MAX_POSITIONS_PER_STRATEGY}\n"
        f"Kite available: ₹{available:,.2f}\n"
        f"Capital base: ₹{capital:,.2f}\n"
        f"Max Positions (Global): {_max_positions()}\n"
        f"Risk Per Trade: {_risk_pct()}%\n"
        f"Max Stock Price: ₹{max_price:,.0f}\n"
        f"Paper Trade: {'ON' if _is_paper_trade() else 'OFF'}\n"
        f"Paused: {'Yes' if is_paused else 'No'}\n"
        f"\n<i>Change with /set bot on|off, /set paper on|off, /set maxpos N, /set risk N, /set maxprice N</i>"
    )
    from shared.telegram import _send
    _send(msg)
