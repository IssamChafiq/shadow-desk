"""Providers, tested offline with recorded-shape responses (no network in tests)."""

from __future__ import annotations

import datetime as dt
import urllib.error
from pathlib import Path

import pandas as pd
import pytest

from shadowdesk.data.providers import build_providers
from shadowdesk.data.providers.base import (
    NoDataError,
    ProviderError,
    ProviderUnavailableError,
    RateLimiter,
    TransientProviderError,
    with_retries,
)
from shadowdesk.data.providers.stooq import StooqProvider, stooq_symbol
from shadowdesk.data.providers.yfinance import YFinanceProvider
from shadowdesk.settings import get_settings

D = dt.date


def yahoo_frame(
    rows: list[tuple[str, float, float, float, float, float, float, float]],
) -> pd.DataFrame:
    """Shape of ``yfinance.Ticker.history(auto_adjust=False, actions=True)``."""
    index = pd.DatetimeIndex([pd.Timestamp(r[0]) for r in rows]).tz_localize("America/New_York")
    return pd.DataFrame(
        {
            "Open": [r[1] for r in rows],
            "High": [r[2] for r in rows],
            "Low": [r[3] for r in rows],
            "Close": [r[4] for r in rows],
            "Adj Close": [r[4] for r in rows],
            "Volume": [r[5] for r in rows],
            "Dividends": [r[6] for r in rows],
            "Stock Splits": [r[7] for r in rows],
        },
        index=index,
    )


# Split-adjusted provider view: 4-for-1 split on 2020-08-31, dividend before it.
YAHOO = yahoo_frame(
    [
        ("2020-08-06", 110.0, 111.0, 109.0, 110.5, 4000.0, 0.205, 0.0),
        ("2020-08-07", 110.5, 112.0, 110.0, 111.0, 4400.0, 0.0, 0.0),
        ("2020-08-28", 126.0, 126.5, 124.5, 124.8, 4800.0, 0.0, 0.0),
        ("2020-08-31", 127.5, 131.0, 126.0, 129.0, 2000.0, 0.0, 4.0),
        ("2020-09-01", 132.7, 134.8, 130.5, 134.1, 1500.0, 0.0, 0.0),
    ]
)


def provider_with(
    frame: pd.DataFrame | Exception, calls: list[object] | None = None
) -> YFinanceProvider:
    def history(symbol: str, start: dt.date, end: dt.date, timeout: float) -> pd.DataFrame:
        if calls is not None:
            calls.append((symbol, start, end))
        if isinstance(frame, Exception):
            raise frame
        return frame

    return YFinanceProvider(
        cache_dir=Path("unused"),
        history_fn=history,
        today=lambda: D(2020, 9, 1),
        sleep=lambda _: None,
        min_request_interval_s=0,
        max_retries=2,
        backoff_base_s=0,
    )


class TestYFinance:
    def test_unsplits_prices_volumes_and_dividends(self) -> None:
        p = provider_with(YAHOO)
        bars = p.fetch_bars("FAKEA", D(2020, 8, 1), D(2020, 9, 1))
        assert bars["session_date"].to_list() == [
            D(2020, 8, 6),
            D(2020, 8, 7),
            D(2020, 8, 28),
            D(2020, 8, 31),
            D(2020, 9, 1),
        ]
        assert bars["close"].to_list() == pytest.approx([442.0, 444.0, 499.2, 129.0, 134.1])
        assert bars["volume"].to_list() == [1000, 1100, 1200, 2000, 1500]
        actions = p.fetch_actions("FAKEA", D(2020, 8, 1), D(2020, 9, 1))
        assert actions.rows() == [
            (D(2020, 8, 6), "dividend", pytest.approx(0.82)),
            (D(2020, 8, 31), "split", 4.0),
        ]

    def test_one_request_serves_bars_and_actions_and_runs_to_today(self) -> None:
        calls: list[object] = []
        p = provider_with(YAHOO, calls)
        p.fetch_bars("FAKEA", D(2020, 8, 1), D(2020, 8, 28))
        p.fetch_actions("FAKEA", D(2020, 8, 1), D(2020, 8, 28))
        # Requested through today (+2 days, end exclusive) even though the caller stops earlier,
        # so a split dated after `end` still un-splits the earlier prices.
        assert calls == [("FAKEA", D(2020, 8, 1), D(2020, 9, 3))]

    def test_window_filter_keeps_the_unsplit_values(self) -> None:
        bars = provider_with(YAHOO).fetch_bars("FAKEA", D(2020, 8, 1), D(2020, 8, 28))
        assert bars["close"].to_list() == pytest.approx([442.0, 444.0, 499.2])

    def test_action_only_rows_are_not_bars(self) -> None:
        frame = yahoo_frame(
            [
                ("2020-08-06", 1.0, 1.0, 1.0, 1.0, 10.0, 0.0, 0.0),
                (
                    "2020-08-07",
                    float("nan"),
                    float("nan"),
                    float("nan"),
                    float("nan"),
                    float("nan"),
                    0.1,
                    0.0,
                ),
            ]
        )
        p = provider_with(frame)
        assert p.fetch_bars("FAKEA", D(2020, 8, 1), D(2020, 8, 31)).height == 1
        assert p.fetch_actions("FAKEA", D(2020, 8, 1), D(2020, 8, 31)).height == 1

    def test_empty_and_missing_columns(self) -> None:
        with pytest.raises(NoDataError):
            provider_with(YAHOO.iloc[0:0]).fetch_bars("FAKEA", D(2020, 8, 1), D(2020, 9, 1))
        with pytest.raises(ProviderError, match="unexpected columns"):
            provider_with(YAHOO.drop(columns=["Close"])).fetch_bars(
                "FAKEA", D(2020, 8, 1), D(2020, 9, 1)
            )
        with pytest.raises(NoDataError):
            provider_with(YAHOO).fetch_bars("FAKEA", D(2019, 1, 1), D(2019, 2, 1))

    def test_rate_limit_is_retried_then_surfaces(self) -> None:
        from yfinance.exceptions import YFRateLimitError

        calls: list[object] = []
        p = provider_with(YFRateLimitError(), calls)
        with pytest.raises(TransientProviderError, match="rate limited"):
            p.fetch_bars("FAKEA", D(2020, 8, 1), D(2020, 9, 1))
        assert len(calls) == 3  # first try + 2 retries

    def test_network_error_is_transient_and_missing_ticker_is_no_data(self) -> None:
        from yfinance.exceptions import YFTickerMissingError

        with pytest.raises(TransientProviderError, match="network error"):
            provider_with(ConnectionError("reset")).fetch_bars(
                "FAKEA", D(2020, 8, 1), D(2020, 9, 1)
            )
        with pytest.raises(NoDataError):
            provider_with(YFTickerMissingError("FAKEA", "delisted")).fetch_bars(
                "FAKEA", D(2020, 8, 1), D(2020, 9, 1)
            )
        with pytest.raises(ProviderError, match="ValueError"):
            provider_with(ValueError("format changed")).fetch_bars(
                "FAKEA", D(2020, 8, 1), D(2020, 9, 1)
            )


CSV = (
    b"Date,Open,High,Low,Close,Volume\n"
    b"2024-01-02,10,11,9,10.5,1000\n"
    b"2024-01-03,10.5,11.5,10,11,1200\n"
)


def stooq_with(response: bytes | Exception, urls: list[str] | None = None) -> StooqProvider:
    def get(url: str, timeout: float) -> bytes:
        if urls is not None:
            urls.append(url)
        if isinstance(response, Exception):
            raise response
        return response

    return StooqProvider(
        http_get=get,
        sleep=lambda _: None,
        min_request_interval_s=0,
        max_retries=1,
        backoff_base_s=0,
    )


class TestStooq:
    def test_parses_csv_and_builds_url(self) -> None:
        urls: list[str] = []
        bars = stooq_with(CSV, urls).fetch_bars("FAKEA", D(2024, 1, 1), D(2024, 1, 31))
        assert bars.rows() == [
            (D(2024, 1, 2), 10.0, 11.0, 9.0, 10.5, 1000),
            (D(2024, 1, 3), 10.5, 11.5, 10.0, 11.0, 1200),
        ]
        assert urls == ["https://stooq.com/q/d/l/?s=fakea.us&d1=20240101&d2=20240131&i=d"]
        assert stooq_with(CSV).fetch_actions("FAKEA", D(2024, 1, 1), D(2024, 1, 31)).is_empty()

    def test_browser_challenge_is_reported_not_bypassed(self) -> None:
        page = b"<!DOCTYPE html><html><noscript>This site requires JavaScript</noscript></html>"
        with pytest.raises(ProviderUnavailableError, match="browser verification"):
            stooq_with(page).fetch_bars("FAKEA", D(2024, 1, 1), D(2024, 1, 31))

    def test_no_data_and_garbage(self) -> None:
        with pytest.raises(NoDataError):
            stooq_with(b"No data").fetch_bars("FAKEA", D(2024, 1, 1), D(2024, 1, 31))
        with pytest.raises(ProviderError, match="unexpected response"):
            stooq_with(b"Error: limit").fetch_bars("FAKEA", D(2024, 1, 1), D(2024, 1, 31))
        with pytest.raises(NoDataError):
            stooq_with(CSV).fetch_bars("FAKEA", D(2023, 1, 1), D(2023, 1, 31))

    def test_http_errors(self) -> None:
        urls: list[str] = []
        err = urllib.error.HTTPError("u", 503, "busy", None, None)  # type: ignore[arg-type]
        with pytest.raises(TransientProviderError):
            stooq_with(err, urls).fetch_bars("FAKEA", D(2024, 1, 1), D(2024, 1, 31))
        assert len(urls) == 2
        with pytest.raises(ProviderError, match="HTTP 404"):
            stooq_with(urllib.error.HTTPError("u", 404, "nf", None, None)).fetch_bars(  # type: ignore[arg-type]
                "FAKEA", D(2024, 1, 1), D(2024, 1, 31)
            )

    def test_supports_us_listings_only(self) -> None:
        p = stooq_with(CSV)
        assert p.supports("BRK-B") and not p.supports("MC.PA")
        assert stooq_symbol("BRK-B") == "brk-b.us"
        with pytest.raises(ProviderError):
            p.fetch_bars("MC.PA", D(2024, 1, 1), D(2024, 1, 31))


def test_rate_limiter_spaces_calls() -> None:
    now = [0.0]
    slept: list[float] = []

    def sleep(s: float) -> None:
        slept.append(s)
        now[0] += s

    limiter = RateLimiter(1.0, clock=lambda: now[0], sleep=sleep)
    limiter.wait()
    now[0] += 0.25
    limiter.wait()
    now[0] += 5
    limiter.wait()
    assert slept == [0.75]


def test_with_retries_backoff_schedule() -> None:
    delays: list[float] = []
    attempts = [0]

    def flaky() -> str:
        attempts[0] += 1
        if attempts[0] < 3:
            raise TransientProviderError("p", "FAKEA", "boom")
        return "ok"

    assert (
        with_retries(
            flaky,
            provider="p",
            symbol="FAKEA",
            max_retries=4,
            backoff_base_s=2,
            sleep=delays.append,
        )
        == "ok"
    )
    assert delays == [2, 4]


def test_build_providers_from_settings() -> None:
    providers = build_providers(get_settings())
    assert [p.name for p in providers] == ["yfinance", "stooq"]
