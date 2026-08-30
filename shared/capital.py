"""
capital.py — Capital management: position sizing, deployed capital tracking.
"""
import logging
from decimal import Decimal

from config.settings import (
    HARD_SL_PCT,
    INITIAL_CAPITAL,
    MAX_POSITIONS,
    MAX_POSITION_SIZE_PCT,
    RISK_PER_TRADE_PCT,
    TABLE_SETTINGS,
    TABLE_TRADES,
)
from shared.dynamo import get_setting, put_setting, scan_open_trades

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)


# ── Capital Read / Write ──────────────────────────────────────────────────────

def get_capital() -> float:
    """Read current capital from DynamoDB swingbot_settings."""
    val = get_setting("capital")
    return float(val) if val is not None else float(INITIAL_CAPITAL)


def set_capital(amount: float) -> None:
    """Persist updated capital to DynamoDB."""
    put_setting("capital", Decimal(str(round(amount, 2))))
    logger.info("Capital updated to %.2f", amount)


# ── Position Sizing ───────────────────────────────────────────────────────────

def calculate_position_size(entry_price: float, capital: float | None = None) -> int:
    """
    Number of shares to buy such that a -HARD_SL_PCT% move never risks
    more than RISK_PER_TRADE_PCT% of total capital.

    Formula:
        max_risk_amount = capital * (RISK_PER_TRADE_PCT / 100)
        risk_per_share  = entry_price * (HARD_SL_PCT / 100)
        quantity        = floor(max_risk_amount / risk_per_share)
    """
    if capital is None:
        capital = get_capital()

    if entry_price <= 0 or capital <= 0:
        return 0

    max_risk_amount = capital * (RISK_PER_TRADE_PCT / 100)
    risk_per_share = entry_price * (HARD_SL_PCT / 100)
    quantity = int(max_risk_amount / risk_per_share)

    # Cap: single position can't exceed MAX_POSITION_SIZE_PCT% of TOTAL capital
    # (use total capital here, not available — this is a concentration limit,
    #  not an affordability check; affordability is handled in can_open_new_trade)
    total_capital = capital if capital is not None else get_capital()
    max_cost = total_capital * (MAX_POSITION_SIZE_PCT / 100)
    if entry_price > 0:
        max_qty_by_cost = int(max_cost / entry_price)
        if quantity > max_qty_by_cost:
            logger.info(
                "Position size capped: risk-based qty=%d reduced to %d "
                "(max %.0f%% of total capital ₹%.2f)",
                quantity, max_qty_by_cost, MAX_POSITION_SIZE_PCT, total_capital,
            )
            quantity = max_qty_by_cost

    logger.debug(
        "Position size: capital=%.2f entry=%.2f qty=%d", capital, entry_price, quantity
    )
    return quantity


# ── Available Capital Check ───────────────────────────────────────────────────

def get_deployed_capital() -> float:
    """
    Sum of (entry_price * remaining_qty) for all currently open trades.

    Uses remaining quantity (total minus filled tranches) so that partial
    exits (T1/T2 tranche hits) correctly reduce deployed capital.
    """
    open_trades = scan_open_trades()
    deployed = 0.0
    for t in open_trades:
        entry = float(t.get("entry_price", 0))
        total_qty = int(t.get("quantity", 0))
        tranches = t.get("tranches") or {}
        filled_qty = sum(
            int(tranche.get("qty", 0))
            for tranche in tranches.values()
            if tranche.get("status") == "filled"
        )
        remaining_qty = max(0, total_qty - filled_qty)
        deployed += entry * remaining_qty
    return deployed


def get_available_capital() -> float:
    """
    Available cash from Kite margins API — always in sync with the real account.

    Falls back to (total_capital - deployed) computed from DynamoDB if the
    Kite call fails (e.g. pre-market when session is stale).
    """
    try:
        from shared.kite_proxy_client import invoke_kite
        margins = invoke_kite("margins", segment="equity")
        available = float(margins.get("net", 0))
        if available > 0:
            logger.info("Available capital from Kite margins: ₹%.2f", available)
            return available
    except Exception as e:
        logger.warning("Kite margins fetch failed (%s) — falling back to DynamoDB calc", e)

    # Fallback: total capital minus what DynamoDB says is deployed
    fallback = max(0.0, get_capital() - get_deployed_capital())
    logger.info("Available capital (fallback): ₹%.2f", fallback)
    return fallback


def can_open_new_trade(entry_price: float) -> bool:
    """
    Returns True if:
      1. Number of open positions < MAX_POSITIONS
      2. Available capital >= cost of the new position
    """
    open_trades = scan_open_trades()
    if len(open_trades) >= MAX_POSITIONS:
        logger.info("Max positions (%d) reached — skipping new trade", MAX_POSITIONS)
        return False

    available = get_available_capital()
    qty = calculate_position_size(entry_price, available)
    if qty <= 0:
        logger.info("Calculated position size is 0 for entry %.2f — skipping new trade", entry_price)
        return False

    cost = entry_price * qty

    if cost > available:
        logger.info(
            "Insufficient capital: need %.2f, available %.2f", cost, available
        )
        return False

    return True


# ── Daily P&L Circuit Breaker ─────────────────────────────────────────────────

def check_daily_loss_limit() -> bool:
    """
    Returns True if daily losses have exceeded DAILY_LOSS_LIMIT_PCT of capital.
    Caller should pause the bot if this returns True.
    """
    from config.settings import DAILY_LOSS_LIMIT_PCT

    capital = get_capital()
    daily_pnl = get_setting("daily_pnl")
    if daily_pnl is None:
        return False

    loss = float(daily_pnl)
    limit = capital * (DAILY_LOSS_LIMIT_PCT / 100)
    if loss < 0 and abs(loss) >= limit:
        logger.warning(
            "Daily loss limit hit: pnl=%.2f limit=%.2f — circuit breaker activated",
            loss,
            limit,
        )
        return True
    return False
