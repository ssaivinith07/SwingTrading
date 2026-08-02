"""
lambda/kite_login/handler.py — Automated morning Kite login Lambda.
Scheduled via EventBridge every Mon-Fri at 8:30 AM IST (3:00 AM UTC).
Refreshes access_token using stored TOTP secret and updates Secrets Manager.
"""
import logging
from config.settings import SECRET_KITE
from shared.kite_client import _get_secret, auto_login
from shared.telegram import send_info, send_error

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)


def handler(event, context):
    logger.info("Starting automated Kite daily login Lambda...")
    try:
        creds = _get_secret(SECRET_KITE)
        if not (creds.get("user_id") and creds.get("password") and creds.get("totp_secret")):
            msg = "⚠️ <b>Kite Login Lambda</b>: Missing user_id, password, or totp_secret in Secrets Manager!"
            logger.error(msg)
            send_error(msg)
            return {"statusCode": 400, "body": msg}

        access_token = auto_login(creds)
        msg = "🔑 <b>Kite Daily Login Successful</b>\nAccess token refreshed and updated in Secrets Manager."
        logger.info(msg)
        send_info(msg)
        return {"statusCode": 200, "body": "OK"}
    except Exception as e:
        msg = f"❌ <b>Kite Daily Login Failed</b>\nError: {e}"
        logger.error(msg)
        send_error(msg)
        raise e
