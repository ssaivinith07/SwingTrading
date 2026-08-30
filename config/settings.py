import os

# ── Region & Environment ──────────────────────────────────────────────────────
REGION = "ap-south-1"
PAPER_TRADE = os.environ.get("IS_PAPER_TRADE", "true").lower() == "true"
TIMEZONE = "Asia/Kolkata"

# ── Capital Defaults ──────────────────────────────────────────────────────────
INITIAL_CAPITAL = 100_000
MAX_POSITIONS = 5
RISK_PER_TRADE_PCT = 2          # % of capital risked per trade
HARD_SL_PCT = 3                 # Hard stop loss %
DAILY_LOSS_LIMIT_PCT = 5        # Circuit breaker: pause if daily loss > 5%

# ── Tranche Targets ────────────────────────────────────────────────────────────
# PLACEHOLDER VALUES — tune these to your own exit strategy.
# TRANCHE_N_PCT = price rise (%) at which that tranche's target GTT fires.
# TRANCHE_N_QTY_PCT = % of total position quantity sold in that tranche
# (the three QTY_PCT values must sum to 100).
TRANCHE_1_PCT = 5
TRANCHE_2_PCT = 10
TRANCHE_3_PCT = 15
TRANCHE_1_QTY_PCT = 34
TRANCHE_2_QTY_PCT = 33
TRANCHE_3_QTY_PCT = 33

# ── Trailing SL Levels ────────────────────────────────────────────────────────
# PLACEHOLDER VALUES — tune to your own risk management.
# As price_rise_pct is reached, current_sl trails up to trail_to_pct.
TRAILING_SL_LEVELS = [
    {"price_rise_pct": 5,  "trail_to_pct": 0},   # trail to breakeven
    {"price_rise_pct": 10, "trail_to_pct": 5},
]

# ── Strategy Configuration ───────────────────────────────────────────────────
STRATEGIES_ENABLED = ["momentum", "mean_reversion", "breakout"]
MAX_POSITIONS_PER_STRATEGY = 2

# ── Scoring Thresholds ────────────────────────────────────────────────────────
# PLACEHOLDER VALUES — see shared/indicators.py score_stock() / passes_entry_filter()
# to implement your own entry logic and matching thresholds.
MIN_SCORE_FOR_ENTRY = 50
RSI_MIN = 30
RSI_MAX = 70
VOLUME_SPIKE_RATIO = 1.5
MAX_STOCK_PRICE = 3_000         # skip stocks above this price (overridable via DynamoDB)
MAX_POSITION_SIZE_PCT = 20      # single trade can't use more than 20% of total capital

# ── DynamoDB Table Names ──────────────────────────────────────────────────────
TABLE_TRADES = "swingbot_trades"
TABLE_SETTINGS = "swingbot_settings"
TABLE_SCAN_RESULTS = "swingbot_scan_results"

# ── S3 ────────────────────────────────────────────────────────────────────────
S3_BUCKET = os.environ.get("S3_BUCKET", "swingbot-trade-logs")

# ── Secrets Manager Keys ──────────────────────────────────────────────────────
SECRET_KITE = "swingbot/kite"
SECRET_TELEGRAM = "swingbot/telegram"

# ── Lambda Timeouts ───────────────────────────────────────────────────────────
LAMBDA_TIMEOUT = 300  # seconds

# ── Stock Universe ────────────────────────────────────────────────────────────
NIFTY50 = [
    "RELIANCE", "TCS", "HDFCBANK", "INFY", "ICICIBANK",
    "HINDUNILVR", "ITC", "KOTAKBANK", "LT", "AXISBANK",
    "BAJFINANCE", "BHARTIARTL", "ASIANPAINT", "MARUTI", "HCLTECH",
    "SUNPHARMA", "TITAN", "WIPRO", "ULTRACEMCO", "ONGC",
    "ADANIENT", "ADANIPORTS", "NTPC", "POWERGRID", "COALINDIA",
    "JSWSTEEL", "TATASTEEL", "HINDALCO", "BAJAJ-AUTO", "BAJAJFINSV",
    "SBILIFE", "HDFCLIFE", "TECHM", "DIVISLAB", "DRREDDY",
    "CIPLA", "EICHERMOT", "GRASIM", "BRITANNIA", "NESTLEIND",
    "APOLLOHOSP", "TATACONSUM", "INDUSINDBK", "SBIN", "M&M",
    "TATAMOTORS", "BPCL", "HEROMOTOCO", "UPL", "SHRIRAMFIN"
]

MIDCAP100 = [
    "ABCAPITAL", "ABFRL", "ACC", "ASHOKLEY", "AUROPHARMA",
    "BANDHANBNK", "BANKBARODA", "BATAINDIA", "BERGEPAINT", "BHEL",
    "BIOCON", "CANBK", "CHOLAFIN", "COLPAL", "CONCOR",
    "COROMANDEL", "CROMPTON", "CUMMINSIND", "DABUR", "DALBHARAT",
    "DEEPAKNTR", "DELTACORP", "ESCORTS", "EXIDEIND", "FEDERALBNK",
    "GMRAIRPORT", "GODREJCP", "GODREJPROP", "GRANULES", "GUJGASLTD",
    "HAL", "HINDPETRO", "IDFCFIRSTB", "IEX", "INDUSTOWER",
    "IRFC", "JINDALSTEL", "JUBLFOOD", "KALYANKJIL", "LALPATHLAB",
    "LICHSGFIN", "LTF", "LUPIN", "MANAPPURAM", "MARICO",
    "MFSL", "MPHASIS", "MRF", "MUTHOOTFIN", "NAM-INDIA",
    "NATIONALUM", "NAUKRI", "NAVINFLUOR", "OBEROIRLTY", "OFSS",
    "PAGEIND", "PERSISTENT", "PFC", "PIIND", "PNB",
    "POLYCAB", "PVRINOX", "RAMCOCEM", "RECLTD", "SAIL",
    "SANOFI", "SHYAMMETL", "SIEMENS", "SRF", "STAR",
    "SUMICHEM", "SUPREMEIND", "SYNGENE", "TATACOMM", "TATACHEM",
    "TATAELXSI", "TTML", "TVSMOTORS", "UBL", "UNIONBANK",
    "UNITDSPR", "VBL", "VEDL", "VOLTAS", "WHIRLPOOL",
    "ZEEL", "ZOMATO", "NYKAA", "POLICYBZR", "DELHIVERY",
    "ADANIGREEN", "ADANITRANS", "ADANIPOWER", "AWL", "CESC",
    "CHAMBLFERT", "FLUOROCHEM", "GLAND", "ICICIGI", "LTTS"
]

STOCK_UNIVERSE = list(set(NIFTY50 + MIDCAP100))
