from __future__ import annotations

from fastapi import APIRouter

from shadowdesk.api.deps import RunServiceDep
from shadowdesk.api.schemas.runs import TrialsOut

router = APIRouter(prefix="/trials", tags=["runs"])


@router.get("/{family}", operation_id="getTrials")
def get_trials(family: str, service: RunServiceDep) -> TrialsOut:
    """How many runs a research family already holds.

    Every run in a family is a trial: the more configurations tried, the more
    likely the best one looks good by luck. The Lab shows this count before
    you run, so each extra trial is a conscious choice.
    """
    count = service.store.count_family(family)
    return TrialsOut(family=family, trial_count=count, next_trial=count + 1)
