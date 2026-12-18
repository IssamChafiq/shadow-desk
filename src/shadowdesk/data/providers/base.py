"""Data-provider contract, errors, rate limiting and retries.

A provider returns **raw, unadjusted** daily OHLCV and the corporate actions
needed to adjust it. Providers never fill gaps or patch bad values. Quality
checks (``shadowdesk.data.quality``) report problems, and the user decides.
"""

from __future__ import annotations

import datetime as dt
import threading
import time
from collections.abc import Callable
from typing import Protocol, runtime_checkable

import polars as pl

from shadowdesk.log import get_logger

log = get_logger(__name__)


class ProviderError(Exception):
    """A provider could not deliver data (network, rate limit, format change...)."""

    def __init__(self, provider: str, symbol: str, message: str) -> None:
        super().__init__(f"{provider}: {symbol}: {message}")
        self.provider = provider
        self.symbol = symbol
        self.message = message


class TransientProviderError(ProviderError):
    """Worth retrying: rate limit, timeout, connection reset, HTTP 5xx."""


class NoDataError(ProviderError):
    """The provider answered but has no bars for this symbol and window."""


class ProviderUnavailableError(ProviderError):
    """The provider refuses automated access (for example a browser challenge).

    Not retried: retrying would not help, and working around the block is not allowed.
    """


@runtime_checkable
class DataProvider(Protocol):
    """Source of raw daily bars and corporate actions for one symbol at a time."""

    name: str

    def fetch_bars(self, symbol: str, start: dt.date, end: dt.date) -> pl.DataFrame:
        """Raw OHLCV for sessions ``start..end`` inclusive (``PROVIDER_BAR_SCHEMA``)."""
        ...

    def fetch_actions(self, symbol: str, start: dt.date, end: dt.date) -> pl.DataFrame:
        """Dividends (per raw share) and splits dated ``start..end`` (``ACTION_SCHEMA``)."""
        ...

    def supports(self, symbol: str) -> bool: ...


class RateLimiter:
    """Enforce a minimum interval between calls (thread-safe), to be a polite client."""

    def __init__(
        self,
        min_interval_s: float,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._min = min_interval_s
        self._clock = clock
        self._sleep = sleep
        self._last: float | None = None
        self._lock = threading.Lock()

    def wait(self) -> None:
        with self._lock:
            now = self._clock()
            if self._last is not None:
                delay = self._last + self._min - now
                if delay > 0:
                    self._sleep(delay)
                    now += delay
            self._last = now


def with_retries[T](
    call: Callable[[], T],
    *,
    provider: str,
    symbol: str,
    max_retries: int,
    backoff_base_s: float,
    sleep: Callable[[float], None] = time.sleep,
) -> T:
    """Run ``call``, retrying :class:`TransientProviderError` with exponential backoff.

    Waits ``backoff_base_s * 2**attempt`` between attempts. Any other error is
    raised at once. After the last attempt the transient error is raised
    unchanged, so the caller can fall back to another provider.
    """
    attempt = 0
    while True:
        try:
            return call()
        except TransientProviderError as exc:
            if attempt >= max_retries:
                raise
            delay = backoff_base_s * (2**attempt)
            log.warning(
                "provider_retry",
                provider=provider,
                symbol=symbol,
                attempt=attempt + 1,
                delay_s=delay,
                error=exc.message,
            )
            sleep(delay)
            attempt += 1
