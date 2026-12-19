"""The pairs screen endpoint and pairs_coint runs on a universe with candidate pairs."""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterator

import numpy as np
import polars as pl
import pytest
from fastapi.testclient import TestClient

from _support.api import wait_for_job
from _support.market import Clock, FakeProvider, utc
from _support.panels import bars_frame
from shadowdesk.api.main import create_app
from shadowdesk.data.calendars import sessions_in_range

API = "/api/v1"
D = dt.date


def _frame(days: list[dt.date], log_close: np.ndarray) -> pl.DataFrame:
    closes = np.exp(log_close).round(4).tolist()
    return bars_frame(days, closes, closes)


@pytest.fixture
def client() -> Iterator[TestClient]:
    days = sessions_in_range("XNYS", D(2021, 1, 4), D(2023, 12, 29))
    rng = np.random.default_rng(3)
    n = len(days)
    log_x = np.log(40) + np.cumsum(rng.normal(0, 0.01, n))
    spread = np.zeros(n)
    for t in range(1, n):
        spread[t] = 0.95 * spread[t - 1] + rng.normal(0, 0.005)  # half-life about 13.5
    log_w = np.log(60) + np.cumsum(rng.normal(0, 0.01, n))
    provider = FakeProvider(
        bars={
            "FAKEX": _frame(days, log_x),
            "FAKEY": _frame(days, log_x + 0.2 + spread),
            "FAKEW": _frame(days, log_w),
        },
        actions={},
    )
    app = create_app(
        web_dist=None,
        providers=lambda: [provider],
        clock=Clock(utc(2023, 12, 30, 22)),
        worker="embedded",
    )
    with TestClient(app) as c:
        r = c.post(f"{API}/data/refresh", json={"symbols": ["FAKEX", "FAKEY", "FAKEW"]})
        assert wait_for_job(c, r.json()["job_id"])["state"] == "succeeded"
        created = c.post(
            f"{API}/universes",
            json={
                "name": "pairs_test",
                "kind": "etf",
                "symbols": ["FAKEX", "FAKEY", "FAKEW"],
                "pairs": [["FAKEY", "FAKEX"], ["FAKEW", "FAKEX"]],
            },
        )
        assert created.status_code == 201, created.text
        yield c


def test_screen_reports_which_pairs_pass_and_why(client: TestClient) -> None:
    r = client.post(f"{API}/strategies/pairs_coint/screen", json={"universe": "pairs_test"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["as_of"] == "2023-12-29" and body["formation"] == 252
    good, bad = body["pairs"]
    assert (good["y"], good["x"], good["passed"]) == ("FAKEY", "FAKEX", True)
    assert good["reasons"][0].endswith("cointegrated") and good["pvalue"] < 0.05
    assert 1 < good["half_life"] < 60 and good["sessions"] == 252
    assert (bad["y"], bad["passed"]) == ("FAKEW", False)
    assert bad["reasons"][0].endswith("not cointegrated")

    early = client.post(
        f"{API}/strategies/pairs_coint/screen",
        json={"pairs": [["fakey", "fakex"]], "as_of": "2021-06-30"},
    ).json()
    assert early["universe"] is None and early["as_of"] == "2021-06-30"
    assert early["pairs"][0]["passed"] is False
    assert early["pairs"][0]["pvalue"] is None  # not tested: JSON null, never NaN
    assert early["pairs"][0]["reasons"][0].startswith("history ")


@pytest.mark.parametrize(
    ("body", "loc"),
    [
        ({}, ["body", "universe"]),
        ({"universe": "core_etf_us"}, ["body", "universe"]),  # no candidate pairs
        ({"universe": "nope"}, ["body", "universe"]),
        ({"pairs": [["FAKEX", "FAKEX"]]}, ["body", "pairs"]),
        ({"pairs": [["FAKEX", "FAKEZ"]]}, ["body", "pairs"]),
        ({"universe": "pairs_test", "params": {"entry_z": 9}}, ["body", "params"]),
    ],
)
def test_screen_field_errors(client: TestClient, body: dict[str, object], loc: list[str]) -> None:
    r = client.post(f"{API}/strategies/pairs_coint/screen", json=body)
    assert r.status_code == 422, r.text
    assert r.json()["errors"][0]["loc"][: len(loc)] == loc


def test_pairs_run_uses_the_universe_pairs_and_needs_shorting(client: TestClient) -> None:
    base = {
        "strategy": "pairs_coint",
        "universe": "pairs_test",
        "start": "2022-01-03",
        "end": "2023-12-29",
        "benchmark": None,
    }
    refused = client.post(f"{API}/runs", json=base)
    assert refused.status_code == 422
    assert refused.json()["errors"][0]["loc"] == ["body", "execution.allow_short"]
    r = client.post(f"{API}/runs", json=base | {"execution": {"allow_short": True}})
    assert r.status_code == 202, r.text
    job = wait_for_job(client, r.json()["job_id"])
    assert job["state"] == "succeeded", job
    run = client.get(f"{API}/runs/{job['result']['run_id']}").json()
    assert run["config"]["params"]["pairs"] == [["FAKEY", "FAKEX"], ["FAKEW", "FAKEX"]]
    assert run["metrics"]["trades"] > 0
    no_pairs = client.post(
        f"{API}/runs",
        json=base | {"universe": None, "symbols": ["FAKEX", "FAKEY"]},
    )
    assert no_pairs.status_code == 422
    assert no_pairs.json()["errors"][0]["loc"] == ["body", "params"]
