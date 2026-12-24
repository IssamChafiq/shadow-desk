"""The trial registry: every configuration tried, by research family.

The best of many backtests looks good even when none of them has any skill
(multiple testing). The Deflated Sharpe Ratio corrects for that, and needs two
numbers per family: how many configurations were tried and how much their
Sharpe ratios differ. This module keeps one row per configuration tried,
whatever tried it, and answers both.

It must not import from ``shadowdesk.runs``: the run store imports it.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from enum import StrEnum

import numpy as np
from sqlalchemy import Connection, func, insert, select

from shadowdesk.analytics.metrics import SESSIONS_PER_YEAR
from shadowdesk.db.engine import Database
from shadowdesk.db.models import TrialRow


class TrialSource(StrEnum):
    RUN = "run"
    SWEEP = "sweep"
    WALK_FORWARD = "walk_forward"


@dataclass(frozen=True)
class TrialStats:
    """What a family's multiple-testing correction is computed from.

    ``count`` is every configuration tried, those without a Sharpe included: they
    were still chances to get lucky. ``daily_variance`` is the sample variance
    (ddof 1) of the trials' non-annualised Sharpe ratios, ``None`` below two
    Sharpes. It is per day because the Deflated Sharpe Ratio compares it with the
    run's own daily Sharpe, on the scale of the daily returns it is tested on.
    """

    family: str
    count: int
    daily_variance: float | None


class TrialRegistry:
    def __init__(self, db: Database) -> None:
        self.db = db

    @staticmethod
    def add(
        conn: Connection,
        *,
        family: str,
        source: TrialSource,
        source_id: str,
        config_hash: str,
        sharpe: float | None,
        post_vault: bool,
        now: dt.datetime,
    ) -> int:
        """Record one trial on ``conn`` and return the family's new trial count.

        ``sharpe`` is annualised. In a :meth:`Database.write` transaction the
        returned count is this trial's own number: no other writer can interleave.
        """
        conn.execute(
            insert(TrialRow).values(
                created_at=now,
                research_family=family,
                source=source.value,
                source_id=source_id,
                config_hash=config_hash,
                sharpe=sharpe,
                post_vault=post_vault,
            )
        )
        count = conn.execute(
            select(func.count()).where(TrialRow.research_family == family)
        ).scalar_one()
        return int(count)

    def record_many(
        self,
        family: str,
        source: TrialSource,
        source_id: str,
        items: Sequence[tuple[str, float | None]],
        *,
        post_vault: bool,
        now: dt.datetime,
    ) -> None:
        """Record a study's trials, ``(config_hash, annualised Sharpe)`` each, all or none."""
        if not items:
            return
        rows = [
            {
                "created_at": now,
                "research_family": family,
                "source": source.value,
                "source_id": source_id,
                "config_hash": config_hash,
                "sharpe": sharpe,
                "post_vault": post_vault,
            }
            for config_hash, sharpe in items
        ]
        with self.db.write() as conn:
            conn.execute(insert(TrialRow), rows)

    def stats(self, families: Collection[str]) -> dict[str, TrialStats]:
        """Trial count and Sharpe dispersion of each family, as of now.

        Read when a result is shown, not stored with it: trials made later also
        weaken earlier results. A family without trials has count 0.
        """
        if not families:
            return {}
        sharpes: dict[str, list[float | None]] = {family: [] for family in families}
        query = select(TrialRow.research_family, TrialRow.sharpe).where(
            TrialRow.research_family.in_(list(sharpes))
        )
        with self.db.read() as conn:
            for family, sharpe in conn.execute(query):
                sharpes[family].append(sharpe)
        return {family: _stats(family, values) for family, values in sharpes.items()}


def _stats(family: str, sharpes: list[float | None]) -> TrialStats:
    known = [s for s in sharpes if s is not None]
    variance = float(np.var(known, ddof=1)) / SESSIONS_PER_YEAR if len(known) > 1 else None
    return TrialStats(family=family, count=len(sharpes), daily_variance=variance)
