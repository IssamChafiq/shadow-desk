"""Stooq CSV provider, the fallback for daily bars.

Stooq publishes daily OHLCV as CSV at ``https://stooq.com/q/d/l/``. Two limits
are worth knowing (see ``docs/DATA.md``):

* Stooq exposes no corporate-action feed, so :meth:`fetch_actions` returns an
  empty frame. Bars ingested from Stooq therefore carry a permanent quality
  warning, because their adjusted basis cannot include dividends.
* As observed on 2026-12-18, Stooq answers non-browser clients with a
  JavaScript proof-of-work challenge. We detect that page and raise
  :class:`ProviderUnavailableError` with a clear message. We never try to solve
  or bypass the challenge.
"""

from __future__ import annotations

import datetime as dt
import io
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable

import polars as pl

from shadowdesk.data.providers.base import (
    NoDataError,
    ProviderError,
    ProviderUnavailableError,
    RateLimiter,
    TransientProviderError,
    with_retries,
)
from shadowdesk.data.schema import PROVIDER_BAR_SCHEMA, conform, empty_actions

NAME = "stooq"
BASE_URL = "https://stooq.com/q/d/l/"
USER_AGENT = "shadowdesk/0.1 (local research tool)"

#: ``(url, timeout_s) -> response body``. Injected in tests.
HttpGet = Callable[[str, float], bytes]


def _http_get(url: str, timeout: float) -> bytes:
    if not url.startswith(BASE_URL):  # never fetch an arbitrary scheme or host
        raise ValueError(f"refusing to fetch {url!r}")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})  # noqa: S310
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
        body: bytes = response.read()
        return body


def stooq_symbol(symbol: str) -> str:
    """Stooq ticker for a US listing: ``SPY`` -> ``spy.us``, ``BRK-B`` -> ``brk-b.us``."""
    return f"{symbol.lower()}.us"


class StooqProvider:
    name = NAME

    def __init__(
        self,
        *,
        min_request_interval_s: float = 1.0,
        max_retries: int = 4,
        backoff_base_s: float = 2.0,
        timeout_s: float = 30.0,
        http_get: HttpGet | None = None,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        self._get = http_get or _http_get
        self._limiter = RateLimiter(min_request_interval_s, sleep=sleep or time.sleep)
        self._max_retries = max_retries
        self._backoff = backoff_base_s
        self._timeout = timeout_s
        self._sleep = sleep or time.sleep

    def supports(self, symbol: str) -> bool:
        """US listings only (no exchange suffix such as ``.PA``)."""
        return bool(symbol) and "." not in symbol

    def fetch_actions(self, symbol: str, start: dt.date, end: dt.date) -> pl.DataFrame:
        return empty_actions()

    def fetch_bars(self, symbol: str, start: dt.date, end: dt.date) -> pl.DataFrame:
        if not self.supports(symbol):
            raise ProviderError(NAME, symbol, "only US listings are available from Stooq")
        query = urllib.parse.urlencode(
            {
                "s": stooq_symbol(symbol),
                "d1": start.strftime("%Y%m%d"),
                "d2": end.strftime("%Y%m%d"),
                "i": "d",
            }
        )
        url = f"{BASE_URL}?{query}"

        def call() -> bytes:
            self._limiter.wait()
            try:
                return self._get(url, self._timeout)
            except urllib.error.HTTPError as exc:
                if exc.code >= 500 or exc.code == 429:
                    raise TransientProviderError(NAME, symbol, f"HTTP {exc.code}") from exc
                raise ProviderError(NAME, symbol, f"HTTP {exc.code}") from exc
            except OSError as exc:  # URLError, timeouts, resets
                raise TransientProviderError(NAME, symbol, f"network error: {exc}") from exc

        body = with_retries(
            call,
            provider=NAME,
            symbol=symbol,
            max_retries=self._max_retries,
            backoff_base_s=self._backoff,
            sleep=self._sleep,
        )
        return parse_csv(symbol, body, start, end)


def parse_csv(symbol: str, body: bytes, start: dt.date, end: dt.date) -> pl.DataFrame:
    text = body.decode("utf-8", errors="replace").lstrip("\ufeff")
    head = text[:200].lower()
    if "<html" in head or "<!doctype" in head:
        raise ProviderUnavailableError(
            NAME,
            symbol,
            "Stooq served a browser verification page instead of CSV; "
            "automated downloads are currently blocked",
        )
    if not text.strip() or text.strip().lower() in {"no data", "brak danych"}:
        raise NoDataError(NAME, symbol, f"no bars between {start} and {end}")
    if not text.startswith("Date,"):
        raise ProviderError(NAME, symbol, f"unexpected response: {text[:60]!r}")

    frame = pl.read_csv(io.StringIO(text), try_parse_dates=False)
    expected = {"Date", "Open", "High", "Low", "Close"}
    if not expected.issubset(frame.columns):
        raise ProviderError(NAME, symbol, f"unexpected CSV columns {frame.columns}")
    if "Volume" not in frame.columns:
        frame = frame.with_columns(pl.lit(None, dtype=pl.Int64).alias("Volume"))
    bars = frame.select(
        pl.col("Date").str.to_date("%Y-%m-%d").alias("session_date"),
        pl.col("Open").alias("open"),
        pl.col("High").alias("high"),
        pl.col("Low").alias("low"),
        pl.col("Close").alias("close"),
        pl.col("Volume").cast(pl.Float64).round(0).alias("volume"),
    )
    bars = conform(bars, PROVIDER_BAR_SCHEMA).filter(pl.col("session_date").is_between(start, end))
    if bars.is_empty():
        raise NoDataError(NAME, symbol, f"no bars between {start} and {end}")
    return bars.sort("session_date")
