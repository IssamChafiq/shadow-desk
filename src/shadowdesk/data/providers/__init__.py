"""Market-data providers."""

from __future__ import annotations

from shadowdesk.data.providers.base import (
    DataProvider,
    NoDataError,
    ProviderError,
    ProviderUnavailableError,
    TransientProviderError,
)
from shadowdesk.settings import Settings

__all__ = [
    "DataProvider",
    "NoDataError",
    "ProviderError",
    "ProviderUnavailableError",
    "TransientProviderError",
    "build_providers",
]


def build_providers(settings: Settings) -> list[DataProvider]:
    """Instantiate the configured providers, primary first (``settings.data.providers``)."""
    from shadowdesk.data.providers.stooq import StooqProvider
    from shadowdesk.data.providers.yfinance import YFinanceProvider

    cfg = settings.data
    providers: list[DataProvider] = []
    for name in cfg.providers:
        if name == "yfinance":
            providers.append(
                YFinanceProvider(
                    cache_dir=settings.paths.cache_dir / "yfinance",
                    min_request_interval_s=cfg.min_request_interval_s,
                    max_retries=cfg.max_retries,
                    backoff_base_s=cfg.backoff_base_s,
                    timeout_s=cfg.request_timeout_s,
                )
            )
        elif name == "stooq":
            providers.append(
                StooqProvider(
                    min_request_interval_s=cfg.min_request_interval_s,
                    max_retries=cfg.max_retries,
                    backoff_base_s=cfg.backoff_base_s,
                    timeout_s=cfg.request_timeout_s,
                )
            )
    return providers
