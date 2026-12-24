"""The trial context of a result: how many configurations stand behind it.

It is read when a result is shown and never stored with it, because trials made
later also weaken earlier results. The Deflated Sharpe Ratio and the expected
maximum Sharpe are not computed yet: both are ``None``.
"""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import select

from shadowdesk.analytics.metrics import Metrics
from shadowdesk.db.models import RunIndex
from shadowdesk.runs.models import RunRecord
from shadowdesk.validation.models import TrialContext
from shadowdesk.validation.trials import TrialRegistry, TrialStats


class TrialContexts:
    def __init__(self, trials: TrialRegistry) -> None:
        self.trials = trials

    def for_metrics(
        self,
        family: str,
        metrics: Metrics,
        post_vault: bool,
        stats: TrialStats | None = None,
    ) -> TrialContext:
        """The context of a result with ``metrics``; pass ``stats`` to avoid a query."""
        stats = stats or self.trials.stats([family])[family]
        return TrialContext(
            family=family,
            trial_count=stats.count,
            dsr=None,
            expected_max_sharpe=None,
            post_vault=post_vault,
        )

    def for_runs(self, records: Sequence[RunRecord]) -> dict[str, TrialContext]:
        """Each run's context by run id, with one query of the trial registry."""
        if not records:
            return {}
        stats = self.trials.stats({r.assumptions.research_family for r in records})
        query = select(RunIndex.run_id).where(
            RunIndex.run_id.in_([r.run_id for r in records]), RunIndex.post_vault.is_(True)
        )
        with self.trials.db.read() as conn:
            tagged = set(conn.execute(query).scalars())
        return {
            r.run_id: self.for_metrics(
                r.assumptions.research_family,
                r.metrics,
                r.run_id in tagged,
                stats[r.assumptions.research_family],
            )
            for r in records
        }
