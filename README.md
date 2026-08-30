# SwingBot — Automated NSE Swing Trading Bot

Fully automated swing trading bot for Indian NSE stocks.  
Built with **Zerodha Kite Connect**, **AWS Lambda + SAM**, **DynamoDB**, and **Telegram**.

---

## Table of Contents

1. [Architecture Overview](#architecture-overview)
2. [Prerequisites](#prerequisites)
3. [One-Time AWS Setup](#one-time-aws-setup)
4. [One-Time Secrets Setup](#one-time-secrets-setup)
5. [One-Time Telegram Setup](#one-time-telegram-setup)
6. [Clone & Local Setup](#clone--local-setup)
7. [Build & Deploy](#build--deploy)
8. [Seed DynamoDB Settings](#seed-dynamodb-settings)
9. [Register Webhook with Telegram](#register-webhook-with-telegram)
10. [Register BotFather Commands](#register-botfather-commands)
11. [Daily Morning Routine (Every Trading Day)](#daily-morning-routine-every-trading-day)
12. [Telegram Bot Commands](#telegram-bot-commands)
13. [Trading Strategy](#trading-strategy)
14. [Project Structure](#project-structure)
15. [Configuration Reference](#configuration-reference)
16. [Lambda Schedule Reference](#lambda-schedule-reference)
17. [Going Live (Disable Paper Trade)](#going-live-disable-paper-trade)
18. [Troubleshooting](#troubleshooting)

---

## Architecture Overview

```
Telegram (you)
    │  commands / alerts
    ▼
API Gateway ──► TelegramBotFunction  (webhook handler)
                        │
          ┌─────────────┼──────────────┐
          ▼             ▼              ▼
   EventBridge      DynamoDB      Secrets Manager
   (schedules)   (trades/settings)  (Kite + TG creds)
          │
          ├──► ScannerFunction    (9:00 AM IST, Mon-Fri)
          ├──► TraderFunction     (9:15 AM IST, Mon-Fri)
          ├──► SLTrackerFunction  (every 5 min, 9:15–3:30 PM IST)
          └──► DailyReportFunction (3:35 PM IST, Mon-Fri)
```

All compute runs on **AWS Lambda (Python 3.12)** in `ap-south-1` (Mumbai).  
No servers to manage. Cost: effectively free at this trading volume.

---

## Prerequisites

Install all of these before you begin:

| Tool | Version | Download |
|------|---------|----------|
| Python | 3.12 | https://python.org |
| AWS CLI v2 | latest | https://aws.amazon.com/cli/ |
| AWS SAM CLI | latest | https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/install-sam-cli.html |
| GNU Make (Windows) | latest | Install via WinGet: `winget install ezwinports.make` |
| Git | latest | https://git-scm.com |

**AWS account requirements:**
- IAM user/role with permissions: Lambda, API Gateway, DynamoDB, S3, CloudFormation, IAM, Secrets Manager, EventBridge
- AWS CLI configured: `aws configure` (region: `ap-south-1`)

**Zerodha requirements:**
- Zerodha account with Kite Connect API access
- Create an app at https://developers.kite.trade → get `api_key` and `api_secret`

**Telegram requirements:**
- Create a bot via [@BotFather](https://t.me/BotFather) → get `bot_token`
- Get your personal chat ID by messaging [@userinfobot](https://t.me/userinfobot)

---

## One-Time AWS Setup

Configure AWS CLI with your credentials:

```powershell
aws configure
# AWS Access Key ID: <your key>
# AWS Secret Access Key: <your secret>
# Default region: ap-south-1
# Default output format: json
```

Verify it works:
```powershell
aws sts get-caller-identity
```

---

## One-Time Secrets Setup

The bot reads Kite and Telegram credentials from AWS Secrets Manager.  
**Must be valid JSON — use the exact commands below (PowerShell quote-stripping workaround).**

### Telegram Secret

```powershell
[System.IO.File]::WriteAllText("$env:TEMP\tg.json", '{"bot_token":"YOUR_BOT_TOKEN","chat_id":"YOUR_CHAT_ID"}')
aws secretsmanager create-secret --name swingbot/telegram --secret-string file://$env:TEMP\tg.json --region ap-south-1
Remove-Item "$env:TEMP\tg.json"
```

Replace `YOUR_BOT_TOKEN` (format: `123456789:ABCdefGhIJKlmNoPQRstuVwxyz`) and `YOUR_CHAT_ID` (format: a numeric string, e.g. `987654321`).

### Kite Secret

```powershell
[System.IO.File]::WriteAllText("$env:TEMP\kite.json", '{"api_key":"YOUR_API_KEY","api_secret":"YOUR_API_SECRET","access_token":""}')
aws secretsmanager create-secret --name swingbot/kite --secret-string file://$env:TEMP\kite.json --region ap-south-1
Remove-Item "$env:TEMP\kite.json"
```

> **Note:** `access_token` starts empty. It gets filled every morning by `scripts/kite_login.py` (see [Daily Morning Routine](#daily-morning-routine-every-trading-day)).

### To update existing secrets (not create):

```powershell
[System.IO.File]::WriteAllText("$env:TEMP\tg.json", '{"bot_token":"...","chat_id":"..."}')
aws secretsmanager update-secret --secret-id swingbot/telegram --secret-string file://$env:TEMP\tg.json --region ap-south-1
Remove-Item "$env:TEMP\tg.json"
```

---

## One-Time Telegram Setup

1. Open Telegram → search for `@BotFather`
2. Send `/newbot` and follow the prompts → get your `bot_token`
3. Get your `chat_id`: message `@userinfobot` → it replies with your ID
4. Store both in Secrets Manager (see above)

---

## Clone & Local Setup

```powershell
git clone <your-repo-url>
cd SwingBot

# Create virtual environment (for local scripts only — not Lambda)
python -m venv venv
.\venv\Scripts\Activate.ps1

# Install local dev dependencies
pip install -r requirements.txt
```

> Lambda dependencies are installed separately by the Makefile during `sam build`.

---

## Build & Deploy

Add GNU Make to PATH (required every new PowerShell session):

```powershell
$env:PATH += ";C:\Users\$env:USERNAME\AppData\Local\Microsoft\WinGet\Packages\ezwinports.make_Microsoft.Winget.Source_8wekyb3d8bbwe\bin"
```

> **Tip:** Add this line to your PowerShell `$PROFILE` so it's permanent.

Build and deploy:

```powershell
cd infra
sam build
sam deploy --capabilities CAPABILITY_NAMED_IAM --no-confirm-changeset
```

First deploy takes ~5 minutes. Subsequent deploys: ~3 minutes.

**What gets deployed:**
- 5 Lambda functions (scanner, trader, sl_tracker, telegram_bot, daily_report)
- API Gateway (webhook endpoint)
- 3 DynamoDB tables (swingbot_trades, swingbot_settings, swingbot_scan_results)
- S3 bucket (trade logs)
- IAM role (SwingBotRole)
- EventBridge rules (schedules)

At the end of deploy, note the **TelegramWebhookUrl** in the Outputs section.

---

## Seed DynamoDB Settings

After first deploy, seed the default settings into DynamoDB:

```powershell
aws dynamodb put-item --table-name swingbot_settings --region ap-south-1 `
  --item '{"setting_key":{"S":"capital"},"value":{"N":"100000"}}'

aws dynamodb put-item --table-name swingbot_settings --region ap-south-1 `
  --item '{"setting_key":{"S":"is_paused"},"value":{"BOOL":false}}'

aws dynamodb put-item --table-name swingbot_settings --region ap-south-1 `
  --item '{"setting_key":{"S":"max_positions"},"value":{"N":"5"}}'

aws dynamodb put-item --table-name swingbot_settings --region ap-south-1 `
  --item '{"setting_key":{"S":"risk_pct"},"value":{"N":"2"}}'

aws dynamodb put-item --table-name swingbot_settings --region ap-south-1 `
  --item '{"setting_key":{"S":"daily_pnl"},"value":{"N":"0"}}'

aws dynamodb put-item --table-name swingbot_settings --region ap-south-1 `
  --item '{"setting_key":{"S":"paper_trade"},"value":{"BOOL":true}}'
```

---

## Register Webhook with Telegram

Replace `YOUR_WEBHOOK_URL` with the value from the SAM deploy Outputs:

```powershell
python -c "
import urllib.request, json
url = 'YOUR_WEBHOOK_URL'  # e.g. https://abc12345.execute-api.ap-south-1.amazonaws.com/Prod/webhook
token = 'YOUR_BOT_TOKEN'
body = json.dumps({'url': url}).encode()
req = urllib.request.Request(
    f'https://api.telegram.org/bot{token}/setWebhook',
    data=body, headers={'Content-Type': 'application/json'}
)
print(urllib.request.urlopen(req).read().decode())
"
```

Verify webhook is registered:
```powershell
python -c "
import urllib.request
token = 'YOUR_BOT_TOKEN'
print(urllib.request.urlopen(f'https://api.telegram.org/bot{token}/getWebhookInfo').read().decode())
"
```

---

## Register BotFather Commands

Send `/setcommands` to `@BotFather`, select your bot, then paste:

```
status - Show bot status and open positions
positions - Show all open positions
pnl - Show today's P&L summary
settings - Show current trading settings
report - Generate today's P&L report
scan - Manually trigger stock scanner
pause - Pause trading (no new entries)
resume - Resume trading
capital - Set trading capital: /capital 15000
exit - Force exit a position: /exit RELIANCE
set - Change a setting: /set paper on|off, /set maxpos N, /set risk N
```

---

## Daily Morning Routine (Every Trading Day)

Zerodha access tokens expire daily. **Run this before 9:00 AM IST every trading day:**

```powershell
cd SwingBot
.\venv\Scripts\Activate.ps1
python scripts/kite_login.py
```

**What it does:**
1. Opens the Zerodha login page in your browser
2. You log in with credentials + TOTP/PIN
3. Browser redirects to `https://127.0.0.1?request_token=XXXX`
4. Paste the full redirect URL into the terminal when prompted
5. Script exchanges it for `access_token` and saves it to Secrets Manager

> If you skip this, the scanner and trader will fail with an authentication error at 9:00 AM.

---

## Telegram Bot Commands

| Command | Description |
|---------|-------------|
| `/status` | Show bot status, capital, open positions with live LTP and P&L% |
| `/positions` | Same as `/status` |
| `/pnl` | Today's closed-trade P&L: realised amount, win/loss count, % return |
| `/settings` | Show all current settings (capital, max positions, risk%, paper mode, paused) |
| `/report` | Full daily P&L report (same as the 3:35 PM auto-report) |
| `/scan` | Manually run the stock scanner right now |
| `/pause` | Pause bot — no new trades will be entered (SL tracker keeps running) |
| `/resume` | Resume bot — scanning and trading active |
| `/capital 15000` | Set trading capital to ₹15,000 |
| `/exit RELIANCE` | Force exit an open position at market price |
| `/set paper on` | Enable paper trading mode (simulated orders) |
| `/set paper off` | **Disable paper trading — live orders will be placed on Zerodha** |
| `/set maxpos 3` | Set maximum simultaneous open positions (1–20) |
| `/set risk 1.5` | Set risk per trade to 1.5% of capital (0.1–10) |

> All commands are **authenticated** — only your registered `chat_id` can control the bot. Any other user gets silently ignored.

---

## Trading Strategy

> **This repo ships with a placeholder strategy, not a tuned one.** The scoring
> weights, entry thresholds, tranche targets and trailing SL levels below are
> round-number defaults meant to prove the pipeline (scan → score → filter →
> trade → trail SL) works end-to-end. Tune `shared/indicators.py`
> (`score_stock`, `passes_entry_filter`) and the constants in
> `config/settings.py` to your own strategy before trading real money.

### Entry Criteria (placeholder — tune in `config/settings.py`)
- RSI inside `RSI_MIN`–`RSI_MAX` band
- Volume spike ≥ `VOLUME_SPIKE_RATIO`× 20-day average
- Minimum score ≥ `MIN_SCORE_FOR_ENTRY` (composite of RSI, MACD, volume, trend — see `score_stock()`)
- No existing open position in the same symbol

### Position Sizing
- Risk per trade: `RISK_PER_TRADE_PCT`% of capital (configurable via `/set risk N`)
- Position size = (Capital × Risk%) / (Entry Price × Hard SL%)

### Exit Strategy (Tranche System — placeholder, tune in `config/settings.py`)
| Tranche | Target | Quantity Sold |
|---------|--------|--------------|
| T1 | `TRANCHE_1_PCT` | `TRANCHE_1_QTY_PCT`% of position |
| T2 | `TRANCHE_2_PCT` | `TRANCHE_2_QTY_PCT`% of position |
| T3 | `TRANCHE_3_PCT` | `TRANCHE_3_QTY_PCT`% of position |

### Stop Loss
- Hard SL: `HARD_SL_PCT`% below entry
- Trailing SL levels are defined in `TRAILING_SL_LEVELS` (list of `price_rise_pct` → `trail_to_pct`)

### Circuit Breaker
- If daily loss exceeds `DAILY_LOSS_LIMIT_PCT`% of capital → bot auto-pauses for the day

---

## Project Structure

```
SwingBot/
├── Makefile                    # SAM custom build — installs deps without Twisted/pywin32
├── requirements.txt            # Local dev dependencies
├── requirements-lambda.txt     # Reference only (Makefile handles Lambda deps)
│
├── config/
│   └── settings.py             # All configuration constants
│
├── shared/
│   ├── capital.py              # Capital read/write (DynamoDB)
│   ├── dynamo.py               # DynamoDB helpers (trades, settings, scan results)
│   ├── indicators.py           # Technical indicators (RSI, MACD, EMA, scoring)
│   ├── kite_client.py          # Zerodha Kite Connect wrapper
│   └── telegram.py             # Telegram message sender + credentials helper
│
├── lambda/
│   ├── scanner/handler.py      # Scans STOCK_UNIVERSE, scores, saves top 10
│   ├── trader/handler.py       # Reads scan results, places buy orders
│   ├── sl_tracker/handler.py   # Checks trailing SL every 5 min during market hours
│   ├── telegram_bot/handler.py # Processes Telegram webhook commands
│   └── daily_report/handler.py # Sends end-of-day P&L report at 3:35 PM IST
│
├── infra/
│   ├── template.yaml           # AWS SAM template (all resources)
│   └── samconfig.toml          # SAM deploy defaults (stack, region, S3)
│
└── scripts/
    └── kite_login.py           # Daily access_token refresh (run before 9 AM IST)
```

---

## Configuration Reference

All defaults are in `config/settings.py`. **Runtime settings** (changeable without redeploying) are stored in DynamoDB `swingbot_settings` and can be changed via Telegram `/set` commands.

| Setting | Default | Change via |
|---------|---------|-----------|
| `capital` | ₹1,00,000 | `/capital AMT` |
| `paper_trade` | `true` | `/set paper on\|off` |
| `max_positions` | 5 | `/set maxpos N` |
| `risk_pct` | 2% | `/set risk N` |
| `is_paused` | `false` | `/pause` / `/resume` |
| `HARD_SL_PCT` | 3% | Edit `settings.py` + redeploy |
| `DAILY_LOSS_LIMIT_PCT` | 5% | Edit `settings.py` + redeploy |
| Tranche targets (5/8/12%) | fixed | Edit `settings.py` + redeploy |
| `STOCK_UNIVERSE` | NSE large/mid-caps | Edit `settings.py` + redeploy |

**Environment variables** (set in `infra/template.yaml` globals):
- `IS_PAPER_TRADE` — initial paper trade flag (overridden by DynamoDB at runtime)
- `AWS_REGION_NAME` — `ap-south-1`
- `S3_BUCKET` — auto-set from CloudFormation

---

## Lambda Schedule Reference

All times are IST (UTC+5:30). Runs **weekdays only (Mon–Fri)**.

| Lambda | IST Time | UTC Cron | Purpose |
|--------|---------|----------|---------|
| ScannerFunction | 9:00 AM | `cron(30 3 ? * MON-FRI *)` | Score all stocks, save top 10 to DynamoDB |
| KiteLoginFunction | 7:45 AM | `cron(15 2 ? * MON-FRI *)` | Daily Zerodha login & access_token refresh |
| TraderFunction | 9:15 AM | `cron(45 3 ? * MON-FRI *)` | Read scan results, place buy orders |
| SLTrackerFunction | Every 5 min, 8:30 AM–4:00 PM | `cron(*/5 3-10 ? * MON-FRI *)` | Check trailing SL, trigger exits |
| DailyReportFunction | 3:35 PM | `cron(5 10 ? * MON-FRI *)` | Send P&L report to Telegram |

> **Off-market hours:** Lambdas are never invoked outside the schedules above. The `is_paused` flag only gates logic *inside* a scheduled invocation.

---

## Going Live (Disable Paper Trade)

After at least **1 week of paper trading** to validate the strategy:

1. Make sure today's `access_token` is fresh (run `kite_login.py`)
2. In Telegram, send: `/set paper off`
3. Confirm with `/settings` — Paper Trade should show `OFF`

> **Warning:** Once paper trade is OFF, the bot places real orders on your Zerodha account. Ensure capital is set correctly with `/capital AMT` first.

To re-enable paper mode anytime: `/set paper on`

---

## Troubleshooting

### `No module named 'twisted'`
The Makefile patches `kiteconnect/__init__.py` after install to remove the `KiteTicker` import line. If you see this error after a clean build, check the Makefile `powershell -Command` line is executing correctly.

### `JSONDecodeError` in Secrets Manager
Secrets must be stored as valid JSON. Use the `[System.IO.File]::WriteAllText()` method shown in [One-Time Secrets Setup](#one-time-secrets-setup) — **do not use PowerShell `aws ... --secret-string '{...}'`** directly as PowerShell strips quotes.

### Bot not responding to commands
1. Check webhook is registered: `getWebhookInfo` (see [Register Webhook](#register-webhook-with-telegram))
2. Check Lambda logs: AWS Console → Lambda → `swingbot-telegram-bot` → Monitor → View logs in CloudWatch
3. Verify `chat_id` in `swingbot/telegram` secret matches your actual Telegram chat ID

### `Runtime.ImportModuleError` on deploy
Usually means a dependency wasn't installed. Run `sam build` again. If it persists, delete `infra/.aws-sam/build/` and rebuild.

### Kite `TokenException: Invalid token` at 9 AM
You forgot to run `python scripts/kite_login.py` before market open. Access tokens expire daily.

### `sam build` fails with `make: command not found`
Add GNU Make to PATH:
```powershell
$env:PATH += ";C:\Users\$env:USERNAME\AppData\Local\Microsoft\WinGet\Packages\ezwinports.make_Microsoft.Winget.Source_8wekyb3d8bbwe\bin"
```

### Check Lambda logs quickly

```powershell
aws logs tail /aws/lambda/swingbot-telegram-bot --follow --region ap-south-1
aws logs tail /aws/lambda/swingbot-scanner --follow --region ap-south-1
aws logs tail /aws/lambda/swingbot-trader --follow --region ap-south-1
```

---

## Deployed Stack Info

| Resource | Value |
|----------|-------|
| Stack name | `swingbot-stack` |
| Region | `ap-south-1` (Mumbai) |
| Webhook URL | Printed in the `TelegramWebhookUrl` output after `sam deploy` — see [Register Webhook with Telegram](#register-webhook-with-telegram) |
| DynamoDB tables | `swingbot_settings`, `swingbot_trades`, `swingbot_scan_results` |
| Secrets | `swingbot/kite`, `swingbot/telegram` |
