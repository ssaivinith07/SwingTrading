"""
scripts/kite_login.py — Daily Kite access_token refresh helper.
Run every morning before 9:00 AM IST.

Usage:
    python scripts/kite_login.py

Flow:
  1. Opens Zerodha login page in browser
  2. You log in with credentials + 2FA
  3. Browser redirects to https://127.0.0.1?request_token=XXXXX&...
  4. Script reads request_token from the redirect URL
  5. Exchanges it for access_token
  6. Saves access_token to AWS Secrets Manager
"""
import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import json
import webbrowser
from urllib.parse import urlparse, parse_qs

import boto3
from kiteconnect.connect import KiteConnect

from config.settings import REGION, SECRET_KITE
from shared.kite_client import generate_access_token, _get_secret


def main():
    creds = _get_secret(SECRET_KITE)
    api_key = creds["api_key"]

    kite = KiteConnect(api_key=api_key)
    login_url = kite.login_url()

    print("=" * 60)
    print("SwingBot — Kite Daily Login")
    print("=" * 60)
    print(f"\nOpening browser to: {login_url}")
    print("\nSteps:")
    print("  1. Log in with your Zerodha credentials + TOTP / 2FA")
    print("  2. After login you will be redirected to a localhost URL")
    print("     that looks like:")
    print("     https://127.0.0.1?request_token=XXXXXX&action=login&status=success")
    print("  3. Copy the FULL redirect URL and paste it below.\n")

    webbrowser.open(login_url)

    redirect_url = input("Paste the full redirect URL here: ").strip()

    try:
        parsed = urlparse(redirect_url)
        params = parse_qs(parsed.query)
        request_token = params.get("request_token", [None])[0]

        if not request_token:
            print("\n❌ Could not find request_token in the URL.")
            print("Make sure you copied the full URL from the browser address bar.")
            sys.exit(1)

        print(f"\nExtracted request_token: {request_token[:10]}...")
        access_token = generate_access_token(request_token)
        print(f"\n✅ access_token saved to AWS Secrets Manager ({SECRET_KITE})")
        print(f"   Token (first 10 chars): {access_token[:10]}...")
        print("\nBot is ready for today's trading session.")

    except Exception as e:
        print(f"\n❌ Error generating access token: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
