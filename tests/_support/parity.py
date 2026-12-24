"""Markets, cases and comparison of the cross-engine parity suite."""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Mapping
from dataclasses import dataclass, replace
from functools import cache
from importlib.metadata import version
from pathlib import Path
from typing import Any

import numpy as np
import polars as pl

from _support.market import make_actions
from _support.panels import FIXTURE_END, FIXTURE_START, bars_frame
from lookahead.test_truncation import ACTIVE_PARAMS, FAKES, _desk_like
from shadowdesk.core.dataview import MarketPanel
from shadowdesk.core.execution import ExecutionConfig
from shadowdesk.core.types import FillTiming
from shadowdesk.data.calendars import sessions_in_range
from shadowdesk.data.schema import PriceBasis
from shadowdesk.engines.base import EngineRequest, RunResult
from shadowdesk.engines.parity import ParityFile, ParityResult
from shadowdesk.engines.reference import ReferenceEngine
from shadowdesk.engines.registry import list_engines
from shadowdesk.strategies.overlays.stack import StackedStrategy, StackParams
from shadowdesk.strategies.sdk import get_strategy, list_strategies, parse_params

STACK = "stack"
STRATEGIES = [*sorted(m.id for m in list_strategies()), STACK]
ENGINES = [e.name for e in list_engines() if e.name != "reference"]
DATASETS = ("trending", "mean_reverting", "real_etf")

#: Distribution whose version the status file records, by engine.
PACKAGES = {"backtrader": "backtrader", "nautilus": "nautilus-trader"}

REAL_ETF = Path(__file__).parents[1] / "fixtures" / "real_etf"
#: The ETF that plays each synthetic symbol's role (dual momentum, pairs, sleeves).
REAL_ROLES = {"FAKE00": "SPY", "FAKE01": "EFA", "FAKE02": "SHY", "FAKE03": "IEF"}


@dataclass(frozen=True, order=True)
class Case:
    engine: str
    strategy: str
    dataset: str
    timing: FillTiming

    @property
    def id(self) -> str:
        return f"{self.engine}-{self.strategy}-{self.dataset}-{self.timing.value}"


CASES = [
    Case(engine, strategy, dataset, timing)
    for engine in ENGINES
    for strategy in STRATEGIES
    for dataset, timing in (
        *((d, FillTiming.NEXT_OPEN) for d in DATASETS),
        ("trending", FillTiming.SAME_CLOSE),
    )
]

#: Cases an engine cannot express, with the reason. A case listed here must differ.
XFAILS: dict[Case, str] = {}


@dataclass(frozen=True)
class Measured:
    status: str
    note: str = ""
    trades: int = 0
    gap_cents: int = 0


# ------------------------------------------------------------------ markets


def _ar1(rng: np.random.Generator, n: int, phi: float, sigma: float) -> np.ndarray:
    out = np.zeros(n)
    for i, shock in enumerate(rng.normal(0, sigma, n)):
        out[i] = phi * (out[i - 1] if i else 0.0) + shock
    return out


def _synthetic(kind: str) -> MarketPanel:
    days = sessions_in_range("XNYS", FIXTURE_START, FIXTURE_END)
    n = len(days)
    rng = np.random.default_rng(23 if kind == "trending" else 37)
    if kind == "trending":
        # each symbol keeps its drift for the whole sample; the signs alternate
        logs = [
            np.cumsum(drift + rng.normal(0, 0.011, n))
            for drift in (0.0007, -0.0005, 0.0004, -0.0003)
        ]
    else:
        # deviations die out around a slowly moving mean
        slow = [np.cumsum(rng.normal(0.0001, 0.002, n)) for _ in range(4)]
        logs = [mean + _ar1(rng, n, 0.94, 0.016) for mean in slow]
        logs[1] = 0.9 * logs[0] + _ar1(rng, n, 0.9, 0.008)  # cointegrated with the first
    bars = {}
    for k, log_price in enumerate(logs):
        closes = 50 * (1 + k) * np.exp(log_price)
        opens = closes * (1 + rng.normal(0, 0.003, n))
        bars[f"FAKE{k:02d}"] = bars_frame(days, opens.tolist(), closes.tolist())
    return MarketPanel.from_frames(bars, {s: make_actions([]) for s in bars}, days)


def _real_etf() -> MarketPanel:
    bars = pl.read_csv(REAL_ETF / "bars.csv", try_parse_dates=True)
    actions = pl.read_csv(REAL_ETF / "actions.csv", try_parse_dates=True)
    symbols = bars["symbol"].unique(maintain_order=True).to_list()
    return MarketPanel.from_frames(
        {s: bars.filter(pl.col("symbol") == s).drop("symbol") for s in symbols},
        {s: actions.filter(pl.col("symbol") == s).drop("symbol") for s in symbols},
        sessions_in_range("XNYS", dt.date(2021, 1, 4), dt.date(2023, 12, 29)),
    )


@cache
def panel(dataset: str) -> MarketPanel:
    return _real_etf() if dataset == "real_etf" else _synthetic(dataset)


# ------------------------------------------------------------------ runs


def _mapped(value: Any, roles: Mapping[str, str]) -> Any:
    if isinstance(value, dict):
        return {k: _mapped(v, roles) for k, v in value.items()}
    if isinstance(value, list):
        return [_mapped(v, roles) for v in value]
    return roles.get(value, value) if isinstance(value, str) else value


def request(strategy_id: str, dataset: str, timing: FillTiming) -> EngineRequest:
    market = panel(dataset)
    roles = REAL_ROLES if dataset == "real_etf" else {}
    if strategy_id == STACK:
        desk = _desk_like()
        sleeves = [
            replace(
                s,
                # a sleeve on the whole synthetic market gets the whole dataset
                symbols=market.symbols
                if s.symbols == FAKES
                else tuple(_mapped(list(s.symbols), roles)),
            )
            for s in desk.sleeves
        ]
        strategy, params = StackedStrategy(sleeves, desk.overlays), StackParams()
    else:
        strategy = get_strategy(strategy_id)
        params = parse_params(strategy, _mapped(ACTIVE_PARAMS.get(strategy_id, {}), roles))
    return EngineRequest(
        panel=market,
        strategy=strategy,
        params=params,
        execution=ExecutionConfig(impact_k=0.3, allow_short=True, fill_timing=timing),
        price_basis=PriceBasis.ADJUSTED,
        initial_capital_cents=10_000_000,
        start_index=min(strategy.warmup_sessions(params), len(market) // 4),
    )


@cache
def reference_result(strategy_id: str, dataset: str, timing: FillTiming) -> RunResult:
    return ReferenceEngine().run(request(strategy_id, dataset, timing))


# ------------------------------------------------------------------ comparison


def _trades(result: RunResult) -> list[tuple[object, ...]]:
    return [(f.session, f.symbol, f.side, f.quantity) for f in result.fills]


def equity_gap_cents(mine: RunResult, reference: RunResult) -> int:
    return max(
        abs(a.equity_cents - b.equity_cents)
        for a, b in zip(mine.equity, reference.equity, strict=True)
    )


def assert_parity(mine: RunResult, reference: RunResult) -> None:
    """Same trades, final equity within 0.1 %, daily correlation above 0.999."""
    assert _trades(mine) == _trades(reference)
    assert [p.session for p in mine.equity] == [p.session for p in reference.equity]
    final = reference.final_equity_cents
    assert abs(mine.final_equity_cents - final) <= 0.001 * abs(final)
    a = np.array([p.equity_cents for p in mine.equity], dtype=float)
    b = np.array([p.equity_cents for p in reference.equity], dtype=float)
    if np.ptp(b) > 0:  # a constant curve has no correlation
        assert np.corrcoef(a, b)[0, 1] > 0.999


# ------------------------------------------------------------------ status file


def _result(cases: dict[Case, Measured]) -> ParityResult:
    traded = len({c.dataset for c, m in cases.items() if m.trades})
    trades = sum(m.trades for m in cases.values())
    gap = max(m.gap_cents for m in cases.values())
    statuses = {m.status for m in cases.values()}
    if "failing" in statuses:
        status, note = "failing", "Differs from the reference: run just test-parity."
    elif "approximate" in statuses:
        status = "approximate"
        note = " ".join(sorted({m.note for m in cases.values() if m.note}))
    else:
        status = "exact"
        within = f"equity within {gap} cent(s)" if gap else "identical equity"
        note = f"Same trades as the reference on {traded} datasets ({trades} trades, {within})."
    return ParityResult.model_validate(
        {
            "status": status,
            "note": note,
            "datasets": traded,
            "trades": trades,
            "max_equity_gap_cents": gap,
        }
    )


def summarise(measured: Mapping[Case, Measured]) -> ParityFile:
    return ParityFile(
        engine_versions={engine: version(PACKAGES[engine]) for engine in ENGINES},
        results={
            engine: {
                strategy: _result(
                    {
                        c: m
                        for c, m in measured.items()
                        if (c.engine, c.strategy) == (engine, strategy)
                    }
                )
                for strategy in STRATEGIES
            }
            for engine in ENGINES
        },
    )


def write_status(found: ParityFile, path: Path) -> None:
    text = json.dumps(found.model_dump(), indent=2, sort_keys=True) + "\n"
    path.write_text(text, encoding="utf-8", newline="\n")


def statuses(file: ParityFile) -> dict[str, object]:
    """What must not drift: the engine versions and each measured status."""
    return {
        "engine_versions": file.engine_versions,
        "statuses": {
            engine: {strategy: r.status for strategy, r in results.items()}
            for engine, results in file.results.items()
        },
    }
