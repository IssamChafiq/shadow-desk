"""NautilusTrader as an execution engine.

Import this package through the engine registry only: it loads the library, which
is an optional extra and takes a few seconds to import.
"""

from shadowdesk.engines.nautilus_adapter.engine import ENGINE_NAME, NautilusEngine

__all__ = ["ENGINE_NAME", "NautilusEngine"]
