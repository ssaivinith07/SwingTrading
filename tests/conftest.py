"""
conftest.py — pytest configuration.
Mocks external packages not installed locally (kiteconnect is SAM-build-only).
"""
import sys
from unittest.mock import MagicMock

# kiteconnect is installed via `pip install --no-deps` during SAM build,
# but is not in the local venv. Mock it so tests that import shared.kite_client
# or lambda/telegram_bot/handler can load without error.
_kc_exceptions = MagicMock()
_kc_exceptions.KiteException = Exception   # real subclass for except clauses

_kc_connect = MagicMock()

_kc = MagicMock()
_kc.connect = _kc_connect
_kc.exceptions = _kc_exceptions

sys.modules.setdefault("kiteconnect", _kc)
sys.modules.setdefault("kiteconnect.connect", _kc_connect)
sys.modules.setdefault("kiteconnect.exceptions", _kc_exceptions)
