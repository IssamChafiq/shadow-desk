from __future__ import annotations

import math

from fastapi import APIRouter

from shadowdesk.analytics.metrics import SESSIONS_PER_YEAR
from shadowdesk.api.deps import ServicesDep
from shadowdesk.api.schemas.runs import TrialsOut

router = APIRouter(prefix="/trials", tags=["runs"])


@router.get("/{family}", operation_id="getTrials")
def get_trials(family: str, services: ServicesDep) -> TrialsOut:
    """How many configurations a research family already holds.

    Every configuration tried in a family is a trial (a run, a sweep point, a
    walk-forward parameter set): the more of them, the more likely the best one
    looks good by luck. The Lab shows this count before you run, so each extra
    trial is a conscious choice.
    """
    stats = services.trials.stats([family])[family]
    sharpe_std: float | None = None
    expected_max_sharpe: float | None = None
    if stats.daily_variance is not None:
        sharpe_std = math.sqrt(stats.daily_variance * SESSIONS_PER_YEAR)
        # The luck benchmark depends on the family only, so any stored run carries it.
        latest = services.runs.store.list(family=family, limit=1)
        if latest:
            context = services.contexts.for_runs(latest)[latest[0].run_id]
            expected_max_sharpe = context.expected_max_sharpe
    return TrialsOut(
        family=family,
        trial_count=stats.count,
        next_trial=stats.count + 1,
        sharpe_std=sharpe_std,
        expected_max_sharpe=expected_max_sharpe,
    )
