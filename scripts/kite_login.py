"""
scripts/kite_login.py — Daily Kite access_token refresh helper.
Automated login via TOTP if user credentials exist in AWS Secrets Manager,
with manual browser login fallback.
"""
import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import json
import webbrowser
from urllib.parse import urlparse, parse_qs
import requests
import pyotp

from kiteconnect.connect import KiteConnect

from config.settings import REGION, SECRET_KITE
from shared.kite_client import _get_secret, _update_secret, auto_login


def manual_login(creds: dict) -> str:
    """Manual browser login fallback."""
    api_key = creds["api_key"]
    kite = KiteConnect(api_key=api_key)
    login_url = kite.login_url()

    print("\nOpening browser for manual login: " + login_url)
    webbrowser.open(login_url)
    redirect_url = input("\nPaste the full redirect URL here: ").strip()

    parsed = urlparse(redirect_url)
    request_token = parse_qs(parsed.query).get("request_token", [None])[0]
    if not request_token:
        raise Exception("Could not find request_token in URL")

    data = kite.generate_session(request_token, api_secret=creds["api_secret"])
    access_token = data["access_token"]
    _update_secret(SECRET_KITE, "access_token", access_token)
    return access_token


def main():
    print("=" * 60)
    print("SwingBot — Daily Kite Login")
    print("=" * 60)

    creds = _get_secret(SECRET_KITE)

    # Check if automated credentials exist
    if creds.get("user_id") and creds.get("password") and creds.get("totp_secret"):
        try:
            token = auto_login(creds)
            print(f"\n✅ Automated Login SUCCESSFUL!")
            print(f"   access_token saved to AWS Secrets Manager: {token[:10]}...")
            return
        except Exception as e:
            print(f"\n⚠️ Automated login failed: {e}")
            print("Falling back to manual browser login...")

    manual_login(creds)


if __name__ == "__main__":
    main()

