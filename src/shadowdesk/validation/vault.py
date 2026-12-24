"""The vault: a locked hold-out period, checked at every research entry point.

Data that no choice was ever made on is the only honest final test of a
strategy. While the vault is locked, a research run or study whose dates
overlap the period is refused (data needed only to warm up indicators is not a
choice, so it is allowed). Opening it is permanent: the unlock is logged with
its period and reason, and everything researched afterwards is tagged
post-vault, because the hold-out may have influenced it. Paper accounts are not
research and are never checked.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable

from sqlalchemy import Connection, func, insert, select

from shadowdesk.db.engine import Database
from shadowdesk.db.models import PaperAccountRow, VaultUnlockRow
from shadowdesk.runs.service import RunSetupError
from shadowdesk.settings import VaultSettings
from shadowdesk.settings_service import SettingsService
from shadowdesk.validation.models import VaultOut, VaultUnlock

ONE_DAY = dt.timedelta(days=1)


class VaultLockedError(RunSetupError):
    """A research request that would look into the locked hold-out period."""

    def __init__(self, start: dt.date, end: dt.date) -> None:
        super().__init__(
            "end",
            f"{start} to {end} is the vault, kept untouched for a final test. "
            f"End the run by {start - ONE_DAY}, or unlock the vault in Settings.",
        )


def _year_before(day: dt.date) -> dt.date:
    """The same calendar day one year earlier (28 February for 29 February)."""
    try:
        return day.replace(year=day.year - 1)
    except ValueError:
        return day.replace(year=day.year - 1, day=28)


def _is_unlocked(conn: Connection, start: dt.date, end: dt.date) -> bool:
    """Whether any logged unlock shares at least one day with ``[start, end]``."""
    found = conn.execute(
        select(VaultUnlockRow.id)
        .where(VaultUnlockRow.period_start <= end, VaultUnlockRow.period_end >= start)
        .limit(1)
    ).first()
    return found is not None


class VaultService:
    def __init__(
        self, *, settings: SettingsService, db: Database, clock: Callable[[], dt.datetime]
    ) -> None:
        self.settings = settings
        self.db = db
        self.clock = clock

    def _period(self, chosen: VaultSettings) -> VaultOut:
        """The hold-out period that ``chosen`` gives, as a locked state without a log.

        The user's dates if given. Otherwise the twelve months before the first
        paper account began (archived ones included): research up to then shaped
        what was traded, so the year just before it is held out. Without any
        account, the twelve months before today.
        """
        if chosen.start is not None and chosen.end is not None:
            return VaultOut(
                start=chosen.start, end=chosen.end, source="settings", locked=True, unlocks=[]
            )
        with self.db.read() as conn:
            inception: dt.date | None = conn.execute(
                select(func.min(PaperAccountRow.inception_date))
            ).scalar_one()
        anchor = inception or self.clock().date()
        return VaultOut(
            start=_year_before(anchor),
            end=anchor - ONE_DAY,
            source="today" if inception is None else "first_paper_account",
            locked=True,
            unlocks=[],
        )

    def _current(self) -> VaultOut:
        """The period in force and whether it is still locked (without the log)."""
        period = self._period(self.settings.effective().vault)
        with self.db.read() as conn:
            unlocked = _is_unlocked(conn, period.start, period.end)
        return period.model_copy(update={"locked": not unlocked})

    def state(self) -> VaultOut:
        """The period, whether it is still an honest hold-out, and every unlock, newest first."""
        current = self._current()
        with self.db.read() as conn:
            rows = conn.execute(
                select(
                    VaultUnlockRow.unlocked_at,
                    VaultUnlockRow.period_start,
                    VaultUnlockRow.period_end,
                    VaultUnlockRow.reason,
                ).order_by(VaultUnlockRow.unlocked_at.desc(), VaultUnlockRow.id.desc())
            ).all()
        unlocks = [VaultUnlock.model_validate(dict(row._mapping)) for row in rows]
        return current.model_copy(update={"unlocks": unlocks})

    def check(self, start: dt.date, end: dt.date) -> None:
        """Refuse research on ``[start, end]`` if it would see the locked hold-out.

        Raises :class:`VaultLockedError` for any shared day. A sample entirely
        before or entirely after the period leaves the hold-out untouched.
        """
        current = self._current()
        if current.locked and start <= current.end and end >= current.start:
            raise VaultLockedError(current.start, current.end)

    def check_update(self, new: VaultSettings) -> None:
        """Refuse a settings change that would open a locked vault without a log entry.

        While locked, the new period must keep every day of the current one
        (both dates empty means the automatic period). It must also not reach
        into a period unlocked earlier: the vault would then count as unlocked.
        """
        current = self._current()
        if not current.locked:
            return
        period = self._period(new)
        locked = f"The vault {current.start} to {current.end} is locked"
        proposed = f"the new period ({period.start} to {period.end})"
        if period.start > current.start or period.end < current.end:
            raise RunSetupError(
                "vault.start",
                f"{locked}: {proposed} must contain all of it. "
                "Extend it, or unlock the vault first.",
            )
        with self.db.read() as conn:
            reopened = _is_unlocked(conn, period.start, period.end)
        if reopened:
            raise RunSetupError(
                "vault.start",
                f"{locked}: {proposed} reaches into one already unlocked, "
                "which would open the vault without a log entry.",
            )

    def unlock(self, reason: str) -> VaultOut:
        """Open the current period for good and log when, what and why.

        A hold-out can only be spent once, so a second unlock is refused.
        """
        period = self._period(self.settings.effective().vault)
        # Check and insert in one write transaction: two unlocks cannot both be logged.
        with self.db.write() as conn:
            if _is_unlocked(conn, period.start, period.end):
                raise RunSetupError(
                    "reason", f"The vault {period.start} to {period.end} is already unlocked."
                )
            conn.execute(
                insert(VaultUnlockRow).values(
                    unlocked_at=self.clock(),
                    period_start=period.start,
                    period_end=period.end,
                    reason=reason,
                )
            )
        return self.state()

    def post_vault(self) -> bool:
        """Whether the vault was ever unlocked, so new research may be influenced by it."""
        with self.db.read() as conn:
            return conn.execute(select(VaultUnlockRow.id).limit(1)).first() is not None
