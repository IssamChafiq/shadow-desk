"""Yahoo Finance provider through the unofficial ``yfinance`` package.

Yahoo serves daily bars that are **split-adjusted**, with volumes and
dividends adjusted too. We ask for unadjusted prices (``auto_adjust=False``)
and then undo the split adjustment with the split list from the same response,
so what we store is the raw series that actually traded. Yahoo's own "repair"
heuristics stay off (``repair=False``), because quietly rewriting prices is
exactly what this app must not do. The quality checks report the problems
instead.

yfinance is unofficial and can break or be rate-limited at any time. Calls go
through a polite rate limiter and exponential-backoff retries, and failures
surface as :class:`ProviderError` with a readable message for the UI.
"""

from __future__ import annotations

import datetime as dt
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pandas as pd
import polars as pl

from shadowdesk.data.adjust import unsplit, unsplit_dividends
from shadowdesk.data.providers.base import (
    NoDataError,
    ProviderError,
    RateLimiter,
    TransientProviderError,
    with_retries,
)
from shadowdesk.data.schema import (
    ACTION_SCHEMA,
    PROVIDER_BAR_SCHEMA,
    ActionType,
    conform,
    empty_actions,
)
from shadowdesk.log import get_logger

log = get_logger(__name__)

NAME = "yfinance"

#: ``(symbol, start, end_exclusive, timeout_s) -> pandas frame`` as returned by
#: ``yfinance.Ticker.history``. Injected in tests so no test ever touches the network.
HistoryFn = Callable[[str, dt.date, dt.date, float], pd.DataFrame]

_configure_lock = threading.Lock()
_configured_cache: Path | None = None


def _configure_yfinance(cache_dir: Path) -> None:
    """Point yfinance's timezone cache at ``var/cache`` and make it raise, not print."""
    global _configured_cache
    with _configure_lock:
        if _configured_cache == cache_dir:
            return
        import yfinance as yf

        cache_dir.mkdir(parents=True, exist_ok=True)
        yf.set_tz_cache_location(str(cache_dir))
        yf.config.debug.hide_exceptions = False
        _configured_cache = cache_dir


def _yahoo_history(symbol: str, start: dt.date, end_exclusive: dt.date, timeout: float) -> Any:
    import yfinance as yf

    return yf.Ticker(symbol).history(
        start=start.isoformat(),
        end=end_exclusive.isoformat(),
        interval="1d",
        auto_adjust=False,
        back_adjust=False,
        actions=True,
        repair=False,
        keepna=True,
        timeout=timeout,
    )


def _classify(exc: Exception, symbol: str) -> ProviderError:
    """Map yfinance and network exceptions onto our error kinds."""
    from yfinance import exceptions as yfe

    if isinstance(exc, yfe.YFRateLimitError):
        return TransientProviderError(NAME, symbol, "rate limited by Yahoo; try again later")
    if isinstance(exc, yfe.YFTickerMissingError):
        return NoDataError(NAME, symbol, str(exc) or "no data found")
    if isinstance(exc, OSError):  # curl_cffi network errors and timeouts subclass OSError
        return TransientProviderError(NAME, symbol, f"network error: {exc}")
    return ProviderError(NAME, symbol, f"{type(exc).__name__}: {exc}")


class YFinanceProvider:
    """Default provider. One HTTP request serves both bars and actions for a window."""

    name = NAME

    def __init__(
        self,
        *,
        cache_dir: Path,
        min_request_interval_s: float = 1.0,
        max_retries: int = 4,
        backoff_base_s: float = 2.0,
        timeout_s: float = 30.0,
        history_fn: HistoryFn | None = None,
        today: Callable[[], dt.date] | None = None,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        if history_fn is None:
            _configure_yfinance(cache_dir)
            history_fn = _yahoo_history
        self._history = history_fn
        self._limiter = RateLimiter(min_request_interval_s, sleep=sleep or time.sleep)
        self._max_retries = max_retries
        self._backoff = backoff_base_s
        self._timeout = timeout_s
        self._today = today or (lambda: dt.datetime.now(dt.UTC).date())
        self._sleep = sleep or time.sleep
        self._cache: tuple[tuple[str, dt.date], tuple[pl.DataFrame, pl.DataFrame]] | None = None
        self._cache_lock = threading.Lock()

    def supports(self, symbol: str) -> bool:
        return bool(symbol) and symbol.strip() == symbol

    def fetch_bars(self, symbol: str, start: dt.date, end: dt.date) -> pl.DataFrame:
        bars, _ = self._fetch(symbol, start)
        out = bars.filter(pl.col("session_date").is_between(start, end))
        if out.is_empty():
            raise NoDataError(NAME, symbol, f"no bars between {start} and {end}")
        return out

    def fetch_actions(self, symbol: str, start: dt.date, end: dt.date) -> pl.DataFrame:
        _, actions = self._fetch(symbol, start)
        return actions.filter(pl.col("ex_date").is_between(start, end))

    # ------------------------------------------------------------------ internals

    def _fetch(self, symbol: str, start: dt.date) -> tuple[pl.DataFrame, pl.DataFrame]:
        """Fetch ``start`` through today and unsplit with every split in the response.

        The request always runs to today, even if the caller wants less. A split
        whose ex-date is today has already rescaled all earlier Yahoo prices. If
        we stopped at yesterday we would never see that split, so we could not
        undo it.
        """
        key = (symbol, start)
        with self._cache_lock:
            if self._cache is not None and self._cache[0] == key:
                return self._cache[1]

        end_exclusive = self._today() + dt.timedelta(days=2)

        def call() -> pd.DataFrame:
            self._limiter.wait()
            try:
                return self._history(symbol, start, end_exclusive, self._timeout)
            except Exception as exc:
                raise _classify(exc, symbol) from exc

        frame = with_retries(
            call,
            provider=NAME,
            symbol=symbol,
            max_retries=self._max_retries,
            backoff_base_s=self._backoff,
            sleep=self._sleep,
        )
        result = self._convert(symbol, frame)
        with self._cache_lock:
            self._cache = (key, result)
        return result

    @staticmethod
    def _convert(symbol: str, frame: pd.DataFrame) -> tuple[pl.DataFrame, pl.DataFrame]:
        if frame is None or len(frame) == 0:
            raise NoDataError(NAME, symbol, "empty response")
        required = {"Open", "High", "Low", "Close", "Volume"}
        if not required.issubset(frame.columns):
            raise ProviderError(NAME, symbol, f"unexpected columns {sorted(frame.columns)}")

        index = pd.DatetimeIndex(frame.index)
        # The index is midnight in the exchange's timezone; its date is the session date.
        dates = [ts.date() for ts in index]

        def column(name: str) -> list[float | None]:
            if name not in frame.columns:
                return [None] * len(frame)
            return [None if pd.isna(v) else float(v) for v in frame[name].tolist()]

        split_adjusted = pl.DataFrame(
            {
                "session_date": dates,
                "open": column("Open"),
                "high": column("High"),
                "low": column("Low"),
                "close": column("Close"),
                "volume": column("Volume"),
            },
            schema={**PROVIDER_BAR_SCHEMA, "volume": pl.Float64()},
        )

        splits = pl.DataFrame(
            {"ex_date": dates, "value": column("Stock Splits")},
            schema={"ex_date": pl.Date(), "value": pl.Float64()},
        ).filter(pl.col("value").is_not_null() & (pl.col("value") > 0))
        dividends = pl.DataFrame(
            {"ex_date": dates, "value": column("Dividends")},
            schema={"ex_date": pl.Date(), "value": pl.Float64()},
        ).filter(pl.col("value").is_not_null() & (pl.col("value") > 0))

        # Yahoo emits a row on each action date. Rows with no prices at all are
        # action-only rows, not bars.
        priced = split_adjusted.filter(
            ~pl.all_horizontal(pl.col(c).is_null() for c in ("open", "high", "low", "close"))
        )
        # Null prices or volumes stay null through the arithmetic; quality checks report them.
        raw = unsplit(priced, splits)
        raw = conform(raw, PROVIDER_BAR_SCHEMA).sort("session_date")

        raw_dividends = unsplit_dividends(dividends, splits)
        actions = pl.concat(
            [
                raw_dividends.with_columns(pl.lit(ActionType.DIVIDEND.value).alias("type")),
                splits.with_columns(pl.lit(ActionType.SPLIT.value).alias("type")),
            ]
        )
        actions = (
            conform(actions, ACTION_SCHEMA).sort("ex_date", "type")
            if not actions.is_empty()
            else empty_actions()
        )
        return raw, actions
