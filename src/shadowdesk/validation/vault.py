"""The vault: a locked hold-out period, checked at every research entry point.

Data that no choice was ever made on is the only honest final test of a
strategy. The period is not enforced yet: ``check`` lets everything through.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable

from shadowdesk.db.engine import Database
from shadowdesk.runs.service import RunSetupError
from shadowdesk.settings import VaultSettings
from shadowdesk.settings_service import SettingsService
from shadowdesk.validation.models import VaultOut


class VaultLockedError(RunSetupError):
    """A research request that would look into the locked hold-out period."""

    def __init__(self, start: dt.date, end: dt.date) -> None:
        super().__init__(
            "end",
            f"{start} to {end} is the vault, kept untouched for a final test. "
            f"End the run by {start - dt.timedelta(days=1)}, or unlock the vault in Settings.",
        )


class VaultService:
    def __init__(
        self, *, settings: SettingsService, db: Database, clock: Callable[[], dt.datetime]
    ) -> None:
        self.settings = settings
        self.db = db
        self.clock = clock

    def state(self) -> VaultOut:
        """A placeholder: a locked period in 1970 without unlocks."""
        return VaultOut(
            start=dt.date(1970, 1, 1),
            end=dt.date(1970, 12, 31),
            source="today",
            locked=True,
            unlocks=[],
        )

    def check(self, start: dt.date, end: dt.date) -> None:
        """Does nothing yet; will raise :class:`VaultLockedError` for a locked overlap."""

    def check_update(self, new: VaultSettings) -> None:
        """Does nothing yet; will refuse shrinking or moving a locked period."""

    def unlock(self, reason: str) -> VaultOut:
        """Not available yet: raises ``NotImplementedError``."""
        raise NotImplementedError("unlocking the vault is not available yet")

    def post_vault(self) -> bool:
        """Always ``False`` for now; will say whether the vault was ever unlocked."""
        return False
