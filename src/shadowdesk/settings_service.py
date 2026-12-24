"""Writable settings: file/env values as the base, user overrides on top.

``Settings`` (YAML, ``.env``, environment) is the base. The schedule, the cost
defaults, the feature flags and the vault period can also be changed from the UI; those overrides
live in the ``app_settings`` table and win over the file. The API process and
the worker are separate processes sharing one database, so the overrides are
read from the database on every call: a new schedule time reaches the worker's
scheduler on its next tick, with no restart and no cache to invalidate.

Cost defaults only apply to paper accounts created afterwards. An existing
account froze its configuration (costs included) at creation, so that its
history stays comparable with itself.
"""

from __future__ import annotations

import datetime as dt
from typing import Any, Literal

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from shadowdesk.db.engine import Database
from shadowdesk.db.models import AppSettingRow
from shadowdesk.settings import (
    CostDefaults,
    FeatureFlags,
    ScheduleSettings,
    Settings,
    VaultSettings,
)

Source = Literal["default", "file", "override"]

#: Sections the user may override, with the model that validates each.
WRITABLE: dict[str, type[BaseModel]] = {
    "schedule": ScheduleSettings,
    "costs": CostDefaults,
    "features": FeatureFlags,
    "vault": VaultSettings,
}


class SettingsService:
    def __init__(self, base: Settings, db: Database) -> None:
        self.base = base
        self.db = db

    def _overrides(self) -> dict[str, dict[str, Any]]:
        with self.db.read() as conn:
            rows = conn.execute(select(AppSettingRow.key, AppSettingRow.value_json)).all()
        return {key: dict(value) for key, value in rows if key in WRITABLE}

    def effective(self) -> Settings:
        """The base settings with the overrides applied."""
        merged: dict[str, BaseModel] = {}
        for name, values in self._overrides().items():
            section: BaseModel = getattr(self.base, name)
            merged[name] = type(section).model_validate({**section.model_dump(), **values})
        return self.base.model_copy(update=merged)

    def schedule(self) -> ScheduleSettings:
        return self.effective().schedule

    def sources(self) -> dict[str, Source]:
        """Where each writable value comes from, keyed ``section.field``."""
        overrides = self._overrides()
        out: dict[str, Source] = {}
        for name in WRITABLE:
            section: BaseModel = getattr(self.base, name)
            for field in type(section).model_fields:
                if field in overrides.get(name, {}):
                    out[f"{name}.{field}"] = "override"
                elif field in section.model_fields_set:
                    out[f"{name}.{field}"] = "file"
                else:
                    out[f"{name}.{field}"] = "default"
        return out

    def update(self, sections: dict[str, BaseModel]) -> None:
        """Store each given section as overrides (already validated by its model)."""
        now = dt.datetime.now(dt.UTC)
        with self.db.write() as conn:
            for name, model in sections.items():
                stmt = sqlite_insert(AppSettingRow).values(
                    key=name, value_json=model.model_dump(mode="json"), updated_at=now
                )
                conn.execute(
                    stmt.on_conflict_do_update(
                        index_elements=["key"],
                        set_={"value_json": stmt.excluded.value_json, "updated_at": now},
                    )
                )
