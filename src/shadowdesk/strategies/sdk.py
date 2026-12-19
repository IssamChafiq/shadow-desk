"""Strategy contract and registry.

A strategy is written once against this contract and runs unchanged on every
engine and in paper accounts. It reads data only through a
:class:`~shadowdesk.core.dataview.DataView` and answers each session close
with a :class:`~shadowdesk.core.types.TargetPortfolio`.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, ClassVar, Literal, Protocol, cast, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from shadowdesk.core.dataview import DataView
from shadowdesk.core.types import TargetPortfolio

Family = Literal["trend", "momentum", "mean_reversion", "stat_arb", "allocation", "ml", "ai"]


class Reference(BaseModel):
    """A source behind a strategy. ``link`` is only set when it is a verified URL."""

    model_config = ConfigDict(frozen=True)

    authors: str
    year: int
    title: str
    link: str | None = None


class StrategyMeta(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str = Field(pattern=r"^[a-z][a-z0-9_]{1,40}$")
    name: str
    family: Family
    summary: str
    """One line."""
    rationale_md: str
    """Economic intuition in plain language, 100-250 words."""
    references: list[Reference]
    data_requirements: list[str]
    default_universe: str
    can_short: bool = False
    """Whether the strategy may emit negative weights (the run must also allow shorting)."""
    rules_md: str = ""
    """The exact rules in plain language (entry, exit, sizing, rebalance), shown in the UI."""
    failure_modes: list[str] = Field(default_factory=list)
    """Market conditions in which the strategy is known to lose, one sentence each."""


@dataclass
class StrategyState:
    """Mutable memory a strategy keeps between sessions (positions entered, counters...).

    The engine creates it once per run with :meth:`Strategy.init_state` and passes
    the same object to every call. It must only ever hold values derived from
    data the strategy has already seen.

    A paper account stops and resumes between sessions, so the values must survive
    :meth:`to_json` / :meth:`from_json`. Allowed: ``None``, bool, int, float (NaN and
    infinities included), str, ``datetime.date``, tuples, lists, dicts with string keys,
    :class:`~shadowdesk.core.types.TargetPortfolio`, nested ``StrategyState`` and dataclasses
    registered with :func:`state_dataclass`. Anything else raises ``TypeError`` at once.
    """

    values: dict[str, Any] = field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        """The values as a JSON-safe tree (tagged where JSON has no native type)."""
        return cast(dict[str, Any], _encode(self.values))

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> StrategyState:
        """Rebuild the state written by :meth:`to_json`; values compare equal to the originals."""
        return cls(cast(dict[str, Any], _decode(dict(data))))


_STATE_DATACLASSES: dict[str, type] = {}


def state_dataclass[C: type](cls: C) -> C:
    """Allow a dataclass inside :class:`StrategyState` (all its fields must be state-safe)."""
    if not dataclasses.is_dataclass(cls):
        raise TypeError(f"{cls.__name__} is not a dataclass")
    _STATE_DATACLASSES[f"{cls.__module__}.{cls.__qualname__}"] = cls
    return cls


def _encode(value: Any) -> Any:
    if value is None or isinstance(value, bool | int | str):
        return value
    if isinstance(value, float):
        if math.isfinite(value):
            return value
        return {"$float": "nan" if math.isnan(value) else ("inf" if value > 0 else "-inf")}
    if isinstance(value, dt.datetime):
        raise TypeError("strategy state cannot hold datetimes, only dates")
    if isinstance(value, dt.date):
        return {"$date": value.isoformat()}
    if isinstance(value, tuple):
        return {"$tuple": [_encode(v) for v in value]}
    if isinstance(value, list):
        return [_encode(v) for v in value]
    if isinstance(value, StrategyState):
        return {"$state": _encode(value.values)}
    if isinstance(value, TargetPortfolio):
        return {
            "$target": {
                "as_of": value.as_of.isoformat(),
                "weights": _encode(dict(value.weights)),
                "reasons": _encode(dict(value.reasons)),
                "diagnostics": _encode({k: dict(v) for k, v in value.diagnostics.items()}),
                "rebalance": value.rebalance,
                "trace": _encode(dict(value.trace)),
            }
        }
    if isinstance(value, Mapping):
        out: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str) or key.startswith("$"):
                raise TypeError(f"strategy state keys must be plain strings, got {key!r}")
            out[key] = _encode(item)
        return out
    name = f"{type(value).__module__}.{type(value).__qualname__}"
    if dataclasses.is_dataclass(value) and name in _STATE_DATACLASSES:
        fields = {f.name: _encode(getattr(value, f.name)) for f in dataclasses.fields(value)}
        return {"$dc": name, "fields": fields}
    item_method = getattr(value, "item", None)  # numpy scalars
    if callable(item_method) and type(value).__module__ == "numpy":
        return _encode(item_method())
    raise TypeError(f"{type(value).__name__} is not allowed in strategy state: {value!r}")


def _decode(data: Any) -> Any:
    if isinstance(data, list):
        return [_decode(v) for v in data]
    if not isinstance(data, dict):
        return data
    if len(data) == 1 or "$dc" in data:
        (tag,) = ("$dc",) if "$dc" in data else data
        if tag == "$float":
            return float(data["$float"])
        if tag == "$date":
            return dt.date.fromisoformat(data["$date"])
        if tag == "$tuple":
            return tuple(_decode(v) for v in data["$tuple"])
        if tag == "$state":
            return StrategyState(_decode(data["$state"]))
        if tag == "$target":
            t = data["$target"]
            return TargetPortfolio(
                dt.date.fromisoformat(t["as_of"]),
                _decode(t["weights"]),
                _decode(t["reasons"]),
                _decode(t["diagnostics"]),
                t["rebalance"],
                _decode(t["trace"]),
            )
        if tag == "$dc":
            cls = _STATE_DATACLASSES.get(data["$dc"])
            if cls is None:
                raise TypeError(f"unknown state dataclass {data['$dc']!r}")
            return cls(**{k: _decode(v) for k, v in data["fields"].items()})
    return {k: _decode(v) for k, v in data.items()}


@runtime_checkable
class Strategy(Protocol):
    meta: ClassVar[StrategyMeta]
    Params: ClassVar[type[BaseModel]]

    def warmup_sessions(self, params: BaseModel) -> int:
        """Sessions of history needed before the first meaningful decision."""
        ...

    def init_state(self, params: BaseModel) -> StrategyState: ...

    def on_session_close(
        self, view: DataView, state: StrategyState, params: BaseModel
    ) -> TargetPortfolio:
        """Decide the target after the close of ``view.as_of``, using data up to it only."""
        ...


class UnknownStrategyError(KeyError):
    pass


class InvalidParamsError(ValueError):
    def __init__(self, strategy_id: str, error: ValidationError) -> None:
        super().__init__(f"invalid parameters for {strategy_id}: {error}")
        self.strategy_id = strategy_id
        self.error = error


_REGISTRY: dict[str, type[Strategy]] = {}


def register_strategy[S: type[Strategy]](cls: S) -> S:
    """Class decorator adding a strategy to the registry under ``meta.id``."""
    strategy_id = cls.meta.id
    existing = _REGISTRY.get(strategy_id)
    if existing is not None and existing is not cls:
        raise ValueError(f"strategy id {strategy_id!r} registered twice")
    words = len(cls.meta.rationale_md.split())
    if not 100 <= words <= 250:
        raise ValueError(f"{strategy_id}: rationale has {words} words, expected 100-250")
    if not cls.meta.rules_md.strip() or not cls.meta.failure_modes:
        raise ValueError(f"{strategy_id}: rules and failure modes are required")
    _REGISTRY[strategy_id] = cls
    return cls


def _load_builtin() -> None:
    # Importing the packages runs their @register_strategy decorators.
    from shadowdesk.strategies import (  # noqa: F401
        allocation,
        mean_reversion,
        momentum,
        stat_arb,
        trend,
    )


def get_strategy(strategy_id: str) -> Strategy:
    """A fresh instance of a registered strategy."""
    _load_builtin()
    try:
        return _REGISTRY[strategy_id]()
    except KeyError:
        raise UnknownStrategyError(strategy_id) from None


def list_strategies() -> list[StrategyMeta]:
    _load_builtin()
    return sorted((cls.meta for cls in _REGISTRY.values()), key=lambda m: (m.family, m.id))


def strategy_ids() -> list[str]:
    return [m.id for m in list_strategies()]


def parse_params(strategy: Strategy, params: dict[str, Any]) -> BaseModel:
    """Validate raw parameters against the strategy's ``Params`` model."""
    try:
        return strategy.Params.model_validate(params)
    except ValidationError as error:
        raise InvalidParamsError(strategy.meta.id, error) from error


def params_as[P: BaseModel](params: BaseModel, kind: type[P]) -> P:
    """Narrow a ``BaseModel`` to the strategy's own ``Params`` class."""
    if not isinstance(params, kind):
        raise TypeError(f"expected {kind.__name__}, got {type(params).__name__}")
    return params


def required_symbols(strategy: Strategy, params: BaseModel) -> list[str]:
    """Symbols the run must contain for these parameters (for example dual momentum's roles).

    Strategies declare them with an optional ``required_symbols(params)`` method; the
    run service checks them at submission so a bad config fails with a field error.
    """
    hook = getattr(strategy, "required_symbols", None)
    return list(hook(params)) if hook is not None else []


def requires_short(strategy: Strategy, params: BaseModel) -> bool:
    """Whether these parameters need short positions (optional ``requires_short`` method)."""
    hook = getattr(strategy, "requires_short", None)
    return bool(hook(params)) if hook is not None else False


def bind_universe(strategy: Strategy, params: BaseModel, pairs: list[tuple[str, str]]) -> BaseModel:
    """Let a strategy take defaults from its universe (optional ``bind_universe_pairs``).

    Pairs trading uses the universe's candidate pairs when none are given; the
    resolved list is then frozen into the run config, so the run is reproducible.
    """
    hook = getattr(strategy, "bind_universe_pairs", None)
    return hook(params, pairs) if hook is not None else params


def setup_problem(strategy: Strategy, params: BaseModel) -> str | None:
    """A reason these resolved parameters cannot run (optional ``setup_problem`` method)."""
    hook = getattr(strategy, "setup_problem", None)
    return hook(params) if hook is not None else None


StrategyFactory = Callable[[], Strategy]
