"""The engines a run can name, loaded only when one is used.

Listing the engines, or asking whether one is installed or can run a
configuration, imports no engine library: Backtrader and NautilusTrader load in
:func:`get_engine` only (NautilusTrader is an optional extra and takes a few
seconds to import).
"""

from __future__ import annotations

import importlib
from dataclasses import dataclass
from importlib.util import find_spec

from shadowdesk.core.config import EngineName
from shadowdesk.core.execution import ExecutionConfig
from shadowdesk.data.schema import PriceBasis
from shadowdesk.engines.base import EngineAdapter


@dataclass(frozen=True, slots=True)
class EngineInfo:
    name: EngineName
    label: str
    module: str
    """The adapter package, imported lazily."""


_ENGINES: dict[EngineName, EngineInfo] = {
    info.name: info
    for info in (
        EngineInfo("reference", "Reference", "shadowdesk.engines.reference"),
        EngineInfo("backtrader", "Backtrader", "shadowdesk.engines.backtrader_adapter"),
        EngineInfo("nautilus", "NautilusTrader", "shadowdesk.engines.nautilus_adapter"),
    )
}

#: The class to build from each adapter package.
_CLASSES: dict[EngineName, str] = {
    "reference": "ReferenceEngine",
    "backtrader": "BacktraderEngine",
    "nautilus": "NautilusEngine",
}

#: The outside library each adapter needs; the reference engine needs none.
_LIBRARIES: dict[EngineName, str] = {"backtrader": "backtrader", "nautilus": "nautilus_trader"}


def list_engines() -> list[EngineInfo]:
    """Every known engine, installed or not, the reference first."""
    return list(_ENGINES.values())


def is_installed(name: EngineName) -> bool:
    """Whether the engine's library is present; nothing is imported."""
    library = _LIBRARIES.get(name)
    return library is None or find_spec(library) is not None


def get_engine(name: EngineName) -> EngineAdapter:
    """A new adapter for one run. Importing it loads the engine's library."""
    module = importlib.import_module(_ENGINES[name].module)
    engine: EngineAdapter = getattr(module, _CLASSES[name])()
    return engine


def engine_limits(name: EngineName) -> list[str]:
    """Short labels of what the engine cannot express, for the run form."""
    return [] if name == "reference" else ["Adjusted prices only", "Whole shares only"]


def unsupported_reason(
    name: EngineName, basis: PriceBasis, execution: ExecutionConfig
) -> str | None:
    """Why the engine cannot run these settings, or ``None`` when it can.

    The outside engines model neither splits nor cash dividends on a held
    position, so they cannot replay what a broker statement shows on raw prices,
    and they are only run on whole shares.
    """
    if name == "reference":
        return None
    label = _ENGINES[name].label
    if basis is PriceBasis.RAW_WITH_ACTIONS:
        return (
            f"{label} runs on adjusted prices only (it applies no splits or dividends to a "
            "held position): choose the adjusted basis or the Reference engine"
        )
    if execution.fractional_shares:
        return (
            f"{label} trades whole shares only: turn fractional shares off "
            "or choose the Reference engine"
        )
    return None
