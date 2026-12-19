"""Fixtures shared by the integration tests."""

from __future__ import annotations

import datetime as dt
import math
from collections.abc import Iterator

import polars as pl
import pytest
from fastapi.testclient import TestClient

from _support.api import API, wait_for_job
from _support.market import Clock, FakeProvider, make_actions, make_bars, utc
from _support.paper_api import LAST
from shadowdesk.api.main import create_app
from shadowdesk.paper import store as paper_store

D = dt.date
NOW = utc(2024, 3, 28, 22)


def _wavy(frame: pl.DataFrame, phase: float) -> pl.DataFrame:
    factor = pl.Series(
        [1 + 0.03 * math.sin(i / 2.5 + phase) for i in range(frame.height)], dtype=pl.Float64
    )
    return frame.with_columns(
        [(pl.col(c) * factor).alias(c) for c in ("open", "high", "low", "close")]
    )


@pytest.fixture
def paper_client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    start = D(2023, 6, 1)
    provider = FakeProvider(
        bars={
            "FAKEA": _wavy(make_bars(start, LAST, base=50), 0.0),
            "FAKEB": _wavy(make_bars(start, LAST, base=80, drift=-0.0004), 1.5),
        },
        actions={"FAKEA": make_actions([(D(2024, 3, 20), "dividend", 0.4)])},
    )
    clock = Clock(NOW)
    monkeypatch.setattr(paper_store, "_now", lambda: clock())
    app = create_app(web_dist=None, providers=lambda: [provider], clock=clock, worker="embedded")
    with TestClient(app) as c:
        r = c.post(f"{API}/data/refresh", json={"symbols": ["FAKEA", "FAKEB"]})
        assert wait_for_job(c, r.json()["job_id"])["state"] == "succeeded"
        yield c
