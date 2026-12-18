"""Application settings.

Precedence (highest first): explicit init kwargs, environment variables
(``SHADOWDESK_`` prefix, ``__`` for nesting), ``.env``, ``config/settings.yaml``,
then the defaults below. Secrets are never read from the YAML file.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field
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
    costs: CostDefaults = CostDefaults()
    schedule: ScheduleSettings = ScheduleSettings()
    features: FeatureFlags = FeatureFlags()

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
