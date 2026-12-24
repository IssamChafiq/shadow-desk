"""Application settings.

Precedence (highest first): explicit init kwargs, environment variables
(``SHADOWDESK_`` prefix, ``__`` for nesting), ``.env``, ``config/settings.yaml``,
then the defaults below. Secrets are never read from the YAML file.
"""

from __future__ import annotations

import datetime as dt
from functools import lru_cache
from pathlib import Path
from typing import Literal, Self
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field, field_validator, model_validator
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    YamlConfigSettingsSource,
)

#: Repository root (``src/shadowdesk/settings.py`` → three levels up).
PROJECT_ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = PROJECT_ROOT / "config"


class ApiSettings(BaseModel):
    # Literal type: binding to anything but localhost is a validation error.
    host: Literal["127.0.0.1"] = "127.0.0.1"
    port: int = Field(default=8000, ge=1024, le=65535)


class PathSettings(BaseModel):
    var_dir: Path = Path("var")

    def resolved_var_dir(self) -> Path:
        return self.var_dir if self.var_dir.is_absolute() else PROJECT_ROOT / self.var_dir

    @property
    def data_dir(self) -> Path:
        return self.resolved_var_dir() / "data"

    @property
    def results_dir(self) -> Path:
        return self.resolved_var_dir() / "results"

    @property
    def logs_dir(self) -> Path:
        return self.resolved_var_dir() / "logs"

    @property
    def cache_dir(self) -> Path:
        return self.resolved_var_dir() / "cache"

    @property
    def db_path(self) -> Path:
        """The application database: jobs, job events and the run index (SQLite)."""
        return self.resolved_var_dir() / "db" / "shadowdesk.sqlite"

    @property
    def user_universes_dir(self) -> Path:
        """User-created universe versions (local state, never committed)."""
        return self.resolved_var_dir() / "universes"


ProviderName = Literal["yfinance", "stooq"]


class DataSettings(BaseModel):
    """Market-data ingestion."""

    providers: list[ProviderName] = ["yfinance", "stooq"]  # pydantic copies defaults
    """Provider order: the first is the primary, the rest are fallbacks tried on failure."""
    history_start: dt.date = dt.date(1990, 1, 2)
    """Earliest date requested on a full ingest (yfinance returns from the listing date)."""
    overlap_sessions: int = Field(default=5, ge=1, le=60)
    """Sessions re-fetched before the last stored bar on an incremental ingest, to detect
    provider revisions (a mismatch triggers a logged full re-ingest, never a silent patch)."""
    min_request_interval_s: float = Field(default=1.0, ge=0)
    """Polite rate limit: minimum seconds between two requests to the same provider."""
    max_retries: int = Field(default=4, ge=0, le=10)
    backoff_base_s: float = Field(default=2.0, ge=0)
    """Exponential backoff: wait base * 2**attempt seconds before retrying."""
    request_timeout_s: float = Field(default=30.0, gt=0)


class CostDefaults(BaseModel):
    """Default trading frictions applied to every run unless overridden.

    Costs are what separate a backtest from a fantasy: a strategy that trades
    often can look brilliant before costs and lose money after them.
    """

    commission_bps: float = Field(default=5.0, ge=0)
    """Commission as basis points of traded notional (5 bps = 0.05 %)."""
    commission_min_usd: float = Field(default=1.0, ge=0)
    """Minimum commission per order; small orders pay this floor."""
    half_spread_bps: float = Field(default=2.0, ge=0)
    """Half the bid-ask spread: what you lose versus the mid price on each fill."""
    impact_k: float = Field(default=0.0, ge=0)
    """Market-impact coefficient; 0 disables impact (fine for liquid ETFs at small size)."""
    rebalance_band: float = Field(default=0.02, ge=0, le=1)
    """Skip trades whose absolute weight change is below this fraction of equity."""
    borrow_cost_bps_per_year: float = Field(default=50.0, ge=0)
    """Annual fee for borrowing shares to sell short, accrued daily."""


class ScheduleSettings(BaseModel):
    timezone: str = "Europe/Paris"
    us_session_run_time: str = Field(default="23:15", pattern=r"^\d{2}:\d{2}$")
    euronext_session_run_time: str = Field(default="18:30", pattern=r"^\d{2}:\d{2}$")

    @field_validator("us_session_run_time", "euronext_session_run_time")
    @classmethod
    def _real_time_of_day(cls, value: str) -> str:
        """``HH:MM`` must be a real time of day (the pattern alone accepts ``25:99``)."""
        try:
            dt.time.fromisoformat(value)
        except ValueError as exc:
            raise ValueError("must be a time of day as HH:MM, 00:00 to 23:59") from exc
        return value

    @field_validator("timezone")
    @classmethod
    def _known_zone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (KeyError, ValueError, OSError) as exc:
            raise ValueError(f"unknown IANA time zone: {value}") from exc
        return value


class WorkerSettings(BaseModel):
    """The background worker that runs jobs."""

    processes: int = Field(default=3, ge=1, le=32)
    """Backtests run in parallel in this many processes (the ``compute`` lane)."""
    poll_interval_s: float = Field(default=0.25, gt=0, le=10)
    """How often the worker looks for queued jobs."""
    heartbeat_s: float = Field(default=5.0, gt=0)
    """How often the worker proves it is alive for each running job."""
    stale_after_s: float = Field(default=30.0, gt=0)
    """A running job whose heartbeat is older than this is marked failed (interrupted)."""


class VaultSettings(BaseModel):
    """The hold-out period kept out of research until it is unlocked.

    Both dates or neither; with neither, the application picks the period itself.
    """

    start: dt.date | None = None
    end: dt.date | None = None

    @model_validator(mode="after")
    def _period(self) -> Self:
        if (self.start is None) != (self.end is None):
            raise ValueError("give both the start and the end of the vault, or neither")
        if self.start is not None and self.end is not None and self.end < self.start:
            raise ValueError("the vault cannot end before it starts")
        return self


class FeatureFlags(BaseModel):
    ai: bool = False
    experimental_strategies: bool = False


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="SHADOWDESK_",
        env_nested_delimiter="__",
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        yaml_file=CONFIG_DIR / "settings.yaml",
        yaml_file_encoding="utf-8",
        extra="ignore",
    )

    base_currency: str = "USD"
    api: ApiSettings = ApiSettings()
    paths: PathSettings = PathSettings()
    data: DataSettings = DataSettings()
    costs: CostDefaults = CostDefaults()
    schedule: ScheduleSettings = ScheduleSettings()
    worker: WorkerSettings = WorkerSettings()
    features: FeatureFlags = FeatureFlags()
    vault: VaultSettings = VaultSettings()

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return (
            init_settings,
            env_settings,
            dotenv_settings,
            YamlConfigSettingsSource(settings_cls),
            file_secret_settings,
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Process-wide settings singleton (cached; tests call ``get_settings.cache_clear()``)."""
    return Settings()
