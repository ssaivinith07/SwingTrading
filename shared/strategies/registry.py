"""
registry.py — Strategy registry and factory for SwingBot multi-strategy engine.
"""
from typing import Dict, List, Optional
from shared.strategies.base import BaseStrategy
from shared.strategies.momentum import MomentumStrategy
from shared.strategies.mean_reversion import MeanReversionStrategy
from shared.strategies.breakout import BreakoutStrategy
from config.settings import STRATEGIES_ENABLED

STRATEGY_REGISTRY: Dict[str, BaseStrategy] = {
    "momentum": MomentumStrategy(),
    "mean_reversion": MeanReversionStrategy(),
    "breakout": BreakoutStrategy(),
}

def get_strategy(strategy_id: str) -> Optional[BaseStrategy]:
    """Retrieve strategy instance by strategy_id."""
    return STRATEGY_REGISTRY.get(strategy_id, STRATEGY_REGISTRY.get("momentum"))

def get_all_strategies() -> List[BaseStrategy]:
    """Retrieve all enabled strategy instances."""
    return [STRATEGY_REGISTRY[sid] for sid in STRATEGIES_ENABLED if sid in STRATEGY_REGISTRY]
