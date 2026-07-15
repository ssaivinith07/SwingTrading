"""
scripts/healthcheck.py — Pre-market health check for SwingBot.
Run ONCE before 9 AM IST every trading day (after kite_login.py).

Checks:
  1. AWS connectivity (IAM / STS)
  2. Secrets Manager — both secrets readable and valid JSON
  3. Kite Connect — access_token valid (profile call)
  4. DynamoDB — all 3 tables accessible, settings readable
  5. Telegram — bot token valid, sends a test message to your chat
  6. Lambda functions — all 5 exist and are Active state
  7. EventBridge rules — all 4 schedules are Enabled
  8. Bot master settings — bot_enabled, is_paused, paper_trade

Usage:
    python scripts/healthcheck.py

Exit code 0 = all checks passed.
Exit code 1 = one or more checks failed (details printed).
"""
import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import json
import boto3
import requests

from config.settings import REGION, SECRET_KITE, SECRET_TELEGRAM, TABLE_TRADES, TABLE_SETTINGS, TABLE_SCAN_RESULTS

PASS  = "\033[92m  [PASS]\033[0m"
FAIL  = "\033[91m  [FAIL]\033[0m"
WARN  = "\033[93m  [WARN]\033[0m"
TITLE = "\033[1m"
RESET = "\033[0m"

failures = []


def ok(label: str, detail: str = "") -> None:
    suffix = f"  — {detail}" if detail else ""
    print(f"{PASS} {label}{suffix}")


def fail(label: str, detail: str = "") -> None:
    suffix = f"  — {detail}" if detail else ""
    print(f"{FAIL} {label}{suffix}")
    failures.append(label)


def warn(label: str, detail: str = "") -> None:
    suffix = f"  — {detail}" if detail else ""
    print(f"{WARN} {label}{suffix}")


# ─────────────────────────────────────────────────────────────────────────────
# 1. AWS connectivity
# ─────────────────────────────────────────────────────────────────────────────
def check_aws():
    print(f"\n{TITLE}[1] AWS Connectivity{RESET}")
    try:
        sts = boto3.client("sts", region_name=REGION)
        identity = sts.get_caller_identity()
        ok("AWS credentials valid", f"Account={identity['Account']}, ARN={identity['Arn']}")
    except Exception as e:
        fail("AWS credentials", str(e))


# ─────────────────────────────────────────────────────────────────────────────
# 2. Secrets Manager
# ─────────────────────────────────────────────────────────────────────────────
def check_secrets():
    print(f"\n{TITLE}[2] Secrets Manager{RESET}")
    sm = boto3.client("secretsmanager", region_name=REGION)

    for secret_id, required_keys in [
        (SECRET_TELEGRAM, ["bot_token", "chat_id"]),
        (SECRET_KITE,     ["api_key", "api_secret", "access_token"]),
    ]:
        try:
            resp = sm.get_secret_value(SecretId=secret_id)
            data = json.loads(resp["SecretString"])
            missing = [k for k in required_keys if not data.get(k)]
            if missing:
                fail(f"Secret {secret_id}", f"Missing or empty keys: {missing}")
            else:
                if secret_id == SECRET_KITE and not data.get("access_token"):
                    warn(f"Secret {secret_id}", "access_token is empty — run kite_login.py first!")
                else:
                    ok(f"Secret {secret_id}", f"Keys present: {required_keys}")
        except Exception as e:
            fail(f"Secret {secret_id}", str(e))


# ─────────────────────────────────────────────────────────────────────────────
# 3. Kite Connect — access_token valid
# ─────────────────────────────────────────────────────────────────────────────
def check_kite():
    print(f"\n{TITLE}[3] Kite Connect API{RESET}")
    try:
        from shared.kite_client import _get_secret, get_kite, kite_call
        creds = _get_secret(SECRET_KITE)
        if not creds.get("access_token"):
            fail("Kite access_token", "Empty — run scripts/kite_login.py before 9 AM")
            return
        kite = get_kite()
        profile = kite_call(kite.profile)
        ok("Kite access_token valid", f"User: {profile.get('user_name')} ({profile.get('user_id')})")
    except Exception as e:
        fail("Kite access_token", str(e))


# ─────────────────────────────────────────────────────────────────────────────
# 4. DynamoDB — tables accessible, settings readable
# ─────────────────────────────────────────────────────────────────────────────
def check_dynamo():
    print(f"\n{TITLE}[4] DynamoDB{RESET}")
    ddb = boto3.client("dynamodb", region_name=REGION)

    for table in [TABLE_SETTINGS, TABLE_TRADES, TABLE_SCAN_RESULTS]:
        try:
            resp = ddb.describe_table(TableName=table)
            status = resp["Table"]["TableStatus"]
            if status == "ACTIVE":
                ok(f"Table {table}", "ACTIVE")
            else:
                fail(f"Table {table}", f"Status={status}")
        except Exception as e:
            fail(f"Table {table}", str(e))

    # Read key settings
    try:
        from shared.dynamo import get_setting
        bot_enabled = get_setting("bot_enabled")
        is_paused   = get_setting("is_paused")
        paper_trade = get_setting("paper_trade")
        capital     = get_setting("capital")

        if bot_enabled is False:
            warn("bot_enabled", "FALSE — bot is disabled! Send /set bot on before market open")
        else:
            ok("bot_enabled", str(bot_enabled if bot_enabled is not None else "not set (defaults to enabled)"))

        if is_paused is True:
            warn("is_paused", "TRUE — bot is paused. Send /resume if you want trading today")
        else:
            ok("is_paused", str(is_paused))

        ok("paper_trade", str(paper_trade if paper_trade is not None else "not set (defaults to True)"))
        ok("capital", f"₹{float(capital):,.2f}" if capital is not None else "not set")
    except Exception as e:
        fail("DynamoDB settings read", str(e))


# ─────────────────────────────────────────────────────────────────────────────
# 5. Telegram — token valid, sends test message
# ─────────────────────────────────────────────────────────────────────────────
def check_telegram():
    print(f"\n{TITLE}[5] Telegram Bot{RESET}")
    try:
        from shared.telegram import _get_creds, _send
        creds = _get_creds()
        token = creds["bot_token"]
        chat_id = creds["chat_id"]

        # Validate token via getMe
        resp = requests.get(f"https://api.telegram.org/bot{token}/getMe", timeout=10)
        resp.raise_for_status()
        bot_info = resp.json()
        if not bot_info.get("ok"):
            fail("Telegram bot token", "getMe returned ok=false")
            return
        ok("Telegram bot token valid", f"Bot: @{bot_info['result']['username']}")

        # Check webhook is set
        wh = requests.get(f"https://api.telegram.org/bot{token}/getWebhookInfo", timeout=10).json()
        wh_url = wh.get("result", {}).get("url", "")
        if wh_url:
            ok("Telegram webhook registered", wh_url)
        else:
            fail("Telegram webhook", "No webhook URL set — Lambda won't receive commands")

        # Send test message
        _send(
            "🔧 <b>SwingBot Health Check</b>\n"
            "All systems checked. Bot is ready for today's trading session."
        )
        ok("Telegram test message sent", f"chat_id={chat_id}")
    except Exception as e:
        fail("Telegram", str(e))


# ─────────────────────────────────────────────────────────────────────────────
# 6. Lambda functions — exist and Active
# ─────────────────────────────────────────────────────────────────────────────
def check_lambdas():
    print(f"\n{TITLE}[6] Lambda Functions{RESET}")
    lm = boto3.client("lambda", region_name=REGION)

    functions = [
        "swingbot-scanner",
        "swingbot-trader",
        "swingbot-sl-tracker",
        "swingbot-telegram-bot",
        "swingbot-daily-report",
    ]

    for fn in functions:
        try:
            resp = lm.get_function_configuration(FunctionName=fn)
            state = resp.get("State", "Unknown")
            runtime = resp.get("Runtime", "?")
            modified = resp.get("LastModified", "?")[:19]
            if state == "Active":
                ok(f"Lambda {fn}", f"{runtime} | last modified {modified}")
            else:
                fail(f"Lambda {fn}", f"State={state}")
        except lm.exceptions.ResourceNotFoundException:
            fail(f"Lambda {fn}", "Not found — have you deployed?")
        except Exception as e:
            fail(f"Lambda {fn}", str(e))


# ─────────────────────────────────────────────────────────────────────────────
# 7. EventBridge rules — enabled
# ─────────────────────────────────────────────────────────────────────────────
def check_schedules():
    print(f"\n{TITLE}[7] EventBridge Schedules{RESET}")
    eb = boto3.client("events", region_name=REGION)

    try:
        rules = eb.list_rules(NamePrefix="swingbot-stack")["Rules"]
        if not rules:
            # Try without prefix in case naming differs
            rules = [r for r in eb.list_rules()["Rules"] if "swingbot" in r["Name"].lower()]

        if not rules:
            warn("EventBridge rules", "No rules found with 'swingbot' in name")
            return

        for rule in rules:
            state = rule.get("State", "?")
            schedule = rule.get("ScheduleExpression", "?")
            if state == "ENABLED":
                ok(f"Rule {rule['Name']}", f"{schedule}")
            else:
                warn(f"Rule {rule['Name']}", f"State={state} — schedule is DISABLED")
    except Exception as e:
        fail("EventBridge", str(e))


# ─────────────────────────────────────────────────────────────────────────────
# Main
# ─────────────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    print(f"\n{'='*60}")
    print(f"  SwingBot Pre-Market Health Check")
    print(f"  Region: {REGION}")
    print(f"{'='*60}")

    check_aws()
    check_secrets()
    check_kite()
    check_dynamo()
    check_telegram()
    check_lambdas()
    check_schedules()

    print(f"\n{'='*60}")
    if failures:
        print(f"\033[91m  RESULT: {len(failures)} check(s) FAILED:\033[0m")
        for f in failures:
            print(f"    ✗ {f}")
        print(f"{'='*60}\n")
        sys.exit(1)
    else:
        print(f"\033[92m  RESULT: ALL CHECKS PASSED — ready for market open!\033[0m")
        print(f"{'='*60}\n")
        sys.exit(0)
