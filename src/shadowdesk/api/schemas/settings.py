from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from shadowdesk.settings import CostDefaults, FeatureFlags, ScheduleSettings, VaultSettings

FROZEN_COSTS_NOTE = (
    "Cost defaults apply to new runs and new paper accounts only. An existing paper "
    "account keeps the costs it was created with."
)


class SettingsResponse(BaseModel):
    """Effective settings and where each value comes from."""

    schedule: ScheduleSettings
    costs: CostDefaults
    features: FeatureFlags
    vault: VaultSettings
    sources: dict[str, Literal["default", "file", "override"]] = Field(
        description="Origin of each value, keyed 'section.field'."
    )
    notes: list[str] = Field(default_factory=lambda: [FROZEN_COSTS_NOTE])


class SettingsUpdate(BaseModel):
    """Sections to override; each given section replaces that section's overrides."""

    schedule: ScheduleSettings | None = None
    costs: CostDefaults | None = None
    features: FeatureFlags | None = None
    vault: VaultSettings | None = None
