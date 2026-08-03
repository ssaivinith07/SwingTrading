"""
kite_client.py — Zerodha Kite Connect wrapper
Reads credentials from AWS Secrets Manager, manages access_token lifecycle.
"""
import json
import logging
import time
from datetime import datetime, timezone

import boto3
from botocore.exceptions import ClientError
from kiteconnect.connect import KiteConnect
from kiteconnect.exceptions import KiteException

from config.settings import REGION, SECRET_KITE, TIMEZONE
from shared.telegram import send_error

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)


# ── Secrets Manager ───────────────────────────────────────────────────────────

def _get_secret(secret_name: str) -> dict:
    """Fetch a JSON secret from AWS Secrets Manager."""
    client = boto3.client("secretsmanager", region_name=REGION)
    try:
        resp = client.get_secret_value(SecretId=secret_name)
        return json.loads(resp["SecretString"])
    except ClientError as e:
        logger.error("Failed to fetch secret %s: %s", secret_name, e)
        raise


def _update_secret(secret_name: str, key: str, value: str) -> None:
    """Update a single key inside a JSON secret."""
    client = boto3.client("secretsmanager", region_name=REGION)
    try:
        current = _get_secret(secret_name)
        current[key] = value
        client.update_secret(SecretId=secret_name, SecretString=json.dumps(current))
        logger.info("Updated secret %s key=%s", secret_name, key)
    except ClientError as e:
        logger.error("Failed to update secret %s: %s", secret_name, e)
        raise


# ── Kite Client Factory ───────────────────────────────────────────────────────

def get_kite() -> KiteConnect:
    """
    Return a fully authenticated KiteConnect instance.
    Always fetches fresh credentials from Secrets Manager so a daily token
    refresh is picked up immediately without needing a Lambda cold start.
    """
    creds = _get_secret(SECRET_KITE)
    kite = KiteConnect(api_key=creds["api_key"])
    kite.set_access_token(creds["access_token"])
    logger.info("KiteConnect initialised")
    return kite


def reset_kite() -> None:
    """No-op kept for backwards compatibility."""
    pass


# ── Token Refresh (called by login helper / morning script) ───────────────────

def generate_access_token(request_token: str) -> str:
    """
    Exchange request_token for access_token and persist it to Secrets Manager.
    Called once per trading day from scripts/kite_login.py.
    """
    creds = _get_secret(SECRET_KITE)
    kite = KiteConnect(api_key=creds["api_key"])
    try:
        data = kite.generate_session(request_token, api_secret=creds["api_secret"])
        access_token: str = data["access_token"]
        _update_secret(SECRET_KITE, "access_token", access_token)
        reset_kite()
        logger.info("access_token refreshed successfully")
        return access_token
    except KiteException as e:
        msg = f"Kite token generation failed: {e}"
        logger.error(msg)
        send_error(msg)
        raise


def auto_login(creds: dict) -> str:
    """Performs fully automated Zerodha login using stored TOTP secret."""
    import re
    from urllib.parse import urlparse, parse_qs
    import requests
    import pyotp

    api_key = creds["api_key"]
    api_secret = creds["api_secret"]
    user_id = creds["user_id"]
    password = creds["password"]
    totp_secret = creds["totp_secret"]

    logger.info("Attempting automated Zerodha login...")
    session = requests.Session()

    # Step 1: Submit credentials
    res1 = session.post(
        "https://kite.zerodha.com/api/login",
        data={"user_id": user_id, "password": password},
        headers={"User-Agent": "Mozilla/5.0"}
    ).json()

    if res1.get("status") != "success":
        raise Exception(f"Login failed: {res1.get('message', res1)}")

    request_id = res1["data"]["request_id"]

    # Step 2: Clean and pad Base32 TOTP secret if needed
    totp_secret_clean = totp_secret.replace(" ", "").replace("-", "").upper()
    missing_padding = len(totp_secret_clean) % 8
    if missing_padding:
        totp_secret_clean += "=" * (8 - missing_padding)

    try:
        totp = pyotp.TOTP(totp_secret_clean)
        twofa_code = totp.now()
    except Exception:
        clean_raw = totp_secret.replace(" ", "").replace("-", "").upper()
        if len(clean_raw) == 25:
            totp = pyotp.TOTP(clean_raw[:24])
            twofa_code = totp.now()
        else:
            raise

    # Step 3: Submit 2FA TOTP
    res2 = session.post(
        "https://kite.zerodha.com/api/twofa",
        data={
            "user_id": user_id,
            "request_id": request_id,
            "twofa_value": twofa_code,
            "twofa_type": "totp"
        },
        headers={"User-Agent": "Mozilla/5.0"}
    ).json()

    if res2.get("status") != "success":
        raise Exception(f"2FA verification failed: {res2.get('message', res2)}")

    # Step 4: OAuth Login to get request_token (2-hop redirect)
    auth_url = f"https://kite.zerodha.com/connect/login?api_key={api_key}&v=3"
    res3 = session.get(auth_url, allow_redirects=False, headers={"User-Agent": "Mozilla/5.0"})
    location = res3.headers.get("Location", "")

    if "connect/finish" in location:
        finish_url = location if location.startswith("http") else f"https://kite.zerodha.com{location}"
        res4 = session.get(finish_url, allow_redirects=False, headers={"User-Agent": "Mozilla/5.0"})
        location = res4.headers.get("Location", "")

    parsed = urlparse(location)
    request_token = parse_qs(parsed.query).get("request_token", [None])[0]

    if not request_token:
        match = re.search(r"request_token=([a-zA-Z0-9]+)", location)
        if match:
            request_token = match.group(1)

    if not request_token:
        raise Exception(f"Failed to retrieve request_token from redirect: {location}")

    # Step 5: Exchange request_token for access_token
    kite = KiteConnect(api_key=api_key)
    data = kite.generate_session(request_token, api_secret=api_secret)
    access_token = data["access_token"]

    _update_secret(SECRET_KITE, "access_token", access_token)
    return access_token



# ── Dynamic Stock Universe ───────────────────────────────────────────────────

# NSE publishes live index CSVs — updated on every reconstitution (Mar/Sep)
_NSE_INDEX_URLS = {
    "nifty50":    "https://archives.nseindia.com/content/indices/ind_nifty50list.csv",
    "midcap100":  "https://archives.nseindia.com/content/indices/ind_niftymidcap100list.csv",
}

_NSE_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Referer": "https://www.nseindia.com/",
    "Accept": "text/html,application/xhtml+xml,*/*",
}


def get_stock_universe(fallback: list[str] | None = None) -> list[str]:
    """
    Fetch the live Nifty 50 + Nifty Midcap 100 constituent symbols from NSE.
    NSE updates these CSVs whenever the index is reconstituted (twice a year).
    Falls back to `fallback` list (static config) if NSE is unreachable.
    """
    import csv
    import io
    import requests as _requests

    symbols: set[str] = set()
    failed: list[str] = []

    for index_name, url in _NSE_INDEX_URLS.items():
        try:
            resp = _requests.get(url, headers=_NSE_HEADERS, timeout=10)
            resp.raise_for_status()
            reader = csv.DictReader(io.StringIO(resp.text))
            for row in reader:
                sym = row.get("Symbol", "").strip()
                if sym:
                    symbols.add(sym)
            logger.info("Fetched %s from NSE (%d symbols so far)", index_name, len(symbols))
        except Exception as e:
            logger.warning("Failed to fetch NSE index %s: %s", index_name, e)
            failed.append(index_name)

    if not symbols:
        logger.warning("All NSE index fetches failed — using static fallback universe")
        return list(fallback or [])

    if failed and fallback:
        # Partial failure: merge NSE results with static list for missing indices
        logger.warning("Partial NSE failure (%s) — merging with static fallback", failed)
        symbols.update(fallback)

    result = sorted(symbols)
    logger.info("Stock universe: %d symbols (live from NSE)", len(result))
    return result


# ── Safe API Wrapper ──────────────────────────────────────────────────────────

_TOKEN_ERRORS = (
    "Invalid `access_token`",
    "Incorrect `api_key` or `access_token`",
    "TokenException",
)

_PERMANENT_ERRORS = (
    "No IPs configured",
    "Invalid `api_key`",
    "PermissionException",
)


def kite_call(fn, *args, retries: int = 3, backoff: float = 2.0, **kwargs):
    """
    Call a KiteConnect method with exponential backoff on transient errors.
    If a token error occurs (bad/expired access token), attempts automatic token
    refresh via auto_login and retries 1 time before raising an error.
    """
    token_relogin_attempted = False

    for attempt in range(1, retries + 1):
        try:
            return fn(*args, **kwargs)
        except KiteException as e:
            err_str = str(e)

            # Check if this is an expired/invalid token error and retry once after auto_login
            if any(t_err in err_str for t_err in _TOKEN_ERRORS) and not token_relogin_attempted:
                token_relogin_attempted = True
                logger.warning("Kite API token error: %s — attempting auto-login refresh & retry (1/1)...", e)
                try:
                    creds = _get_secret(SECRET_KITE)
                    if creds.get("user_id") and creds.get("password") and creds.get("totp_secret"):
                        new_token = auto_login(creds)
                        if hasattr(fn, "__self__") and hasattr(fn.__self__, "set_access_token"):
                            fn.__self__.set_access_token(new_token)
                        logger.info("Auto-login token refresh successful during API call retry")
                        return fn(*args, **kwargs)
                except Exception as relogin_err:
                    logger.error("Auto-login token refresh during API retry failed: %s", relogin_err)

            # Permanent errors (IP restriction, bad api_key, permission denied, or repeated token failure)
            if any(p in err_str for p in _PERMANENT_ERRORS) or any(t_err in err_str for t_err in _TOKEN_ERRORS):
                msg = f"Kite API permanent error (not retrying): {e}"
                logger.error(msg)
                send_error(msg)
                raise
            if attempt == retries:
                msg = f"Kite API call failed after {retries} attempts: {e}"
                logger.error(msg)
                send_error(msg)
                raise
            wait = backoff ** attempt
            logger.warning("Kite API error (attempt %d/%d): %s — retrying in %.1fs", attempt, retries, e, wait)
            time.sleep(wait)
