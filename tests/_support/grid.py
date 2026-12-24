"""Noisy synthetic market and run configs for the evaluator tests."""

from __future__ import annotations

import datetime as dt
import math
from typing import Any

import numpy as np
import polars as pl

from _support.market import Clock, FakeProvider, make_actions, make_bars, utc
from shadowdesk.core.config import RunConfig
from shadowdesk.data.quality import CheckStatus
from shadowdesk.services import Services, build_services
from shadowdesk.settings import get_settings

D = dt.date
SYMBOLS = ["FAKEA", "FAKEB", "FAKEC", "FAKED"]
DATA_START, LAST = D(2019, 1, 2), D(2024, 3, 28)


def _noisy(seed: int) -> pl.DataFrame:
    """A random walk with changing volatility, so a GARCH fit has something to find."""
    frame = make_bars(DATA_START, LAST)
    rng = np.random.default_rng(seed)
    n = len(frame)
    scale = 0.008 * (1.0 + 0.8 * np.sin(np.arange(n) / (40.0 + seed)))
    close = (40.0 + 10 * seed) * np.exp(np.cumsum(rng.normal(0.0003, 1.0, n) * scale))
    open_ = close * np.exp(rng.normal(0.0, 0.002, n))
    return frame.with_columns(
        pl.Series("open", open_),
        pl.Series("high", np.maximum(open_, close) * (1 + math.e / 1000)),
        pl.Series("low", np.minimum(open_, close) * (1 - math.e / 1000)),
        pl.Series("close", close),
    )


def _before_split(frame: pl.DataFrame, ex_date: dt.date, ratio: float) -> pl.DataFrame:
    """Prices as traded: ``ratio`` times higher before the split's ex-date."""
    old = pl.col("session_date") < ex_date
    return frame.with_columns(
        pl.when(old).then(pl.col(c) * ratio).otherwise(pl.col(c)).alias(c)
        for c in ("open", "high", "low", "close")
    )


def build_market() -> Services:
    """Services over four ingested symbols with dividends and a split."""
    actions = {
        "FAKEA": make_actions([(D(2021, 5, 14), "dividend", 0.7), (D(2023, 2, 10), "split", 2.0)]),
        "FAKEC": make_actions([(D(2022, 8, 12), "dividend", 0.4)]),
    }
    bars = {s: _noisy(i + 1) for i, s in enumerate(SYMBOLS)}
    bars["FAKEA"] = _before_split(bars["FAKEA"], D(2023, 2, 10), 2.0)
    provider = FakeProvider(bars=bars, actions=actions)
    clock = Clock(utc(2024, 3, 28, 22))
    services = build_services(get_settings(), providers=lambda: [provider], clock=clock)
    outcomes = services.data.ingestor().refresh_many(SYMBOLS, full=False)
    assert all(o.error is None for o in outcomes), outcomes
    reports = services.data.quality_reports()
    assert not [r.symbol for r in reports if r.status is CheckStatus.ERROR], reports
    return services


def single(**over: Any) -> RunConfig:
    fields: dict[str, Any] = {
        "strategy": "sma_cross",
        "params": {"fast": 5, "slow": 20},
        "symbols": ["FAKEA", "FAKEB"],
        "start": D(2023, 1, 3),
        "end": LAST,
        "benchmark": None,
    }
    return RunConfig(**(fields | over))


def stack(**over: Any) -> RunConfig:
    fields: dict[str, Any] = {
        "strategy": "stack",
        "symbols": None,
        "params": {},
        "sleeves": [
            {"strategy": "sma_cross", "params": {"fast": 5, "slow": 20}, "symbols": SYMBOLS[:2]},
            {"strategy": "ts_momentum", "params": {"lookback": 60}, "symbols": SYMBOLS[1:]},
        ],
        "overlays": [
            {"id": "vol_target", "params": {"estimator": "garch", "garch_min_obs": 252}},
        ],
    }
    return single(**(fields | over))


class Sink:
    """A progress sink that records; ``cancel`` is what a test flips."""

    def __init__(self) -> None:
        self.cancel = False
        self.messages: list[str] = []
        self.fractions: list[float] = []

    def report(self, message: str, **_: object) -> None:
        self.messages.append(message)

    def progress(self, fraction: float, message: str) -> None:
        self.fractions.append(fraction)

    @property
    def cancel_requested(self) -> bool:
        return self.cancel

    def raise_if_cancelled(self) -> None: ...
