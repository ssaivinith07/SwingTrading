"""
shared/kite_proxy_client.py — Client for the kite_proxy Lambda.

All Lambdas (scanner, trader, sl_tracker, telegram_bot) call invoke_kite()
instead of using kite_call() directly.  Every Kite API request flows through
the single kite_proxy Lambda (ReservedConcurrency=1), so only one AWS Lambda
container ever contacts Kite — giving one stable outbound IP to whitelist.

Usage:
    from shared.kite_proxy_client import invoke_kite
    quotes = invoke_kite("ltp", ["NSE:RELIANCE", "NSE:TCS"])
    order_id = invoke_kite("place_order", variety="regular", ...)
"""
import json
import logging
import time

import boto3
from botocore.exceptions import ClientError

from config.settings import REGION

logger = logging.getLogger(__name__)

_PROXY_FUNCTION_NAME = "swingbot-kite-proxy"
_lambda_client = None


def _get_lambda():
    global _lambda_client
    if _lambda_client is None:
        _lambda_client = boto3.client("lambda", region_name=REGION)
    return _lambda_client


def invoke_kite(method: str, *args, **kwargs):
    """
    Invoke a KiteConnect method via the kite_proxy Lambda.

    Retries up to 3 times if the proxy is throttled (ReservedConcurrency=1
    means only one concurrent execution; rare contention triggers a 429).

    Args:
        method:  KiteConnect method name, e.g. "ltp", "instruments",
                 "historical_data", "place_order", "place_gtt", "get_gtts",
                 "modify_gtt", "profile".
        *args:   Positional arguments forwarded to the Kite method.
        **kwargs: Keyword arguments forwarded to the Kite method.

    Returns:
        The JSON-deserialised Kite API result.  Note: datetime objects are
        returned as ISO-format strings (serialised by kite_proxy).

    Raises:
        Exception: If the proxy returns an error or all retries are exhausted.
    """
    payload = json.dumps({"method": method, "args": list(args), "kwargs": kwargs})

    for attempt in range(1, 4):
        try:
            resp = _get_lambda().invoke(
                FunctionName=_PROXY_FUNCTION_NAME,
                InvocationType="RequestResponse",
                Payload=payload,
            )
            raw = json.loads(resp["Payload"].read())

            # Lambda wraps unhandled exceptions as {"errorMessage": ..., "errorType": ...}
            if isinstance(raw, dict) and "errorMessage" in raw and "errorType" in raw:
                raise Exception(
                    f"kite_proxy [{raw.get('errorType')}]: {raw.get('errorMessage')}"
                )
            return raw

        except ClientError as e:
            code = e.response["Error"]["Code"]
            if code == "TooManyRequestsException" and attempt < 3:
                wait = 2 ** attempt
                logger.warning(
                    "kite_proxy throttled (attempt %d/3) — retrying in %ds", attempt, wait
                )
                time.sleep(wait)
                continue
            raise
