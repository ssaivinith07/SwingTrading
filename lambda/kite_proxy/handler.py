"""
lambda/kite_proxy/handler.py — Kite API Proxy Lambda.

ALL Kite API calls from every other Lambda route through this single function.
It runs with ReservedConcurrency=1, guaranteeing only one container ever
exists → one stable outbound IP → whitelist that one IP in Kite Developer
Console and it works permanently.

Payload schema:
    {"method": "ltp", "args": [["NSE:RELIANCE"]], "kwargs": {}}

Returns:
    JSON-serializable Kite API result (datetime objects converted to ISO strings).
"""
import datetime
import json
import logging

from shared.kite_client import get_kite, kite_call

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)


def _json_default(obj):
    """Custom JSON serializer for types not handled by the default encoder."""
    if isinstance(obj, (datetime.datetime, datetime.date)):
        return obj.isoformat()
    if hasattr(obj, "__float__"):
        return float(obj)
    raise TypeError(f"Object of type {type(obj)} is not JSON serializable")


def handler(event, context):
    method = event.get("method")
    args = event.get("args", [])
    kwargs = event.get("kwargs", {})

    logger.info("kite_proxy: method=%s args_len=%d", method, len(args))

    if not method:
        raise ValueError("Missing 'method' in kite_proxy event payload")

    # Special pseudo-method: return this Lambda container's public outbound IP
    if method == "__myip__":
        import urllib.request
        ip = urllib.request.urlopen("https://api.ipify.org", timeout=5).read().decode().strip()
        return {"ip": ip}

    kite = get_kite()
    fn = getattr(kite, method)
    result = kite_call(fn, *args, **kwargs)

    # Round-trip through JSON to convert datetimes → ISO strings and any
    # other non-serializable types before Lambda returns the payload.
    return json.loads(json.dumps(result, default=_json_default))
