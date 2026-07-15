"""
scripts/seed_dynamo.py — Seed swingbot_settings table with default values.
Run once after DynamoDB tables are created.

Usage:
    python scripts/seed_dynamo.py
"""
import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import boto3
from decimal import Decimal
from config.settings import REGION, TABLE_SETTINGS, INITIAL_CAPITAL, MAX_POSITIONS, RISK_PER_TRADE_PCT

dynamodb = boto3.resource("dynamodb", region_name=REGION)
table = dynamodb.Table(TABLE_SETTINGS)

defaults = [
    {"key": "capital",        "value": Decimal(str(INITIAL_CAPITAL))},
    {"key": "is_paused",      "value": False},
    {"key": "max_positions",  "value": MAX_POSITIONS},
    {"key": "risk_pct",       "value": Decimal(str(RISK_PER_TRADE_PCT))},
    {"key": "daily_pnl",      "value": Decimal("0")},
]

for item in defaults:
    table.put_item(Item=item)
    print(f"Seeded: {item['key']} = {item['value']}")

print("\nDynamoDB seed complete.")
