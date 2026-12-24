"""Backtrader as an execution engine.

Import this package through the engine registry only: it loads the library.
"""

from shadowdesk.engines.backtrader_adapter.engine import ENGINE_NAME, BacktraderEngine

__all__ = ["ENGINE_NAME", "BacktraderEngine"]
