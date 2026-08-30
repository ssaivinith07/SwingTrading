"""
lambda/kite_login/handler.py — Automated morning Kite login Lambda.
Scheduled via EventBridge every Mon-Fri at 7:45 AM IST (2:15 AM UTC).
Refreshes access_token using stored TOTP secret and updates Secrets Manager.
"""
import logging
import time
from config.settings import SECRET_KITE
from shared.kite_client import _get_secret, auto_login
from shared.telegram import send_info, send_error

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)


def handler(event, context):
    logger.info("Starting automated Kite daily login Lambda...")
    creds = _get_secret(SECRET_KITE)
    if not (creds.get("user_id") and creds.get("password") and creds.get("totp_secret")):
        msg = "⚠️ <b>Kite Login Lambda</b>: Missing user_id, password, or totp_secret in Secrets Manager!"
        logger.error(msg)
        send_error(msg)
        return {"statusCode": 400, "body": msg}

    max_retries = 1
    last_exception = None

    for attempt in range(1 + max_retries):
        try:
            if attempt > 0:
                logger.info("Retrying Kite daily login (attempt %d/%d)...", attempt + 1, 1 + max_retries)
                time.sleep(3)  # Wait 3 seconds before retry attempt

            access_token = auto_login(creds)
            msg = "🔑 <b>Kite Daily Login Successful</b>\nAccess token refreshed and updated in Secrets Manager."
            if attempt > 0:
                msg += f"\n<i>(Succeeded on retry attempt {attempt + 1})</i>"
            logger.info(msg)
            send_info(msg)
            return {"statusCode": 200, "body": "OK"}
        except Exception as e:
            last_exception = e
            logger.warning("Kite daily login attempt %d failed: %s", attempt + 1, e)

    msg = f"❌ <b>Kite Daily Login Failed</b> (after {1 + max_retries} attempts)\nError: {last_exception}"
    logger.error(msg)
    send_error(msg)
    raise last_exception
