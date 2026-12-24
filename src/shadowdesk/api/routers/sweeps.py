from __future__ import annotations

from fastapi import APIRouter, status

from shadowdesk.api.deps import ServicesDep, domain_errors
from shadowdesk.api.schemas.runs import StudyAccepted
from shadowdesk.validation.models import SweepOut, SweepRequest

router = APIRouter(prefix="/sweeps", tags=["sweeps"])


@router.post("", operation_id="createSweep", status_code=status.HTTP_202_ACCEPTED)
def create_sweep(request: SweepRequest, services: ServicesDep) -> StudyAccepted:
    """Queue a parameter sweep of a stored run; every point that runs is a trial."""
    with domain_errors():
        study = services.sweeps.submit(request)
    return StudyAccepted.model_validate(study, from_attributes=True)


@router.get("/{study_id}", operation_id="getSweep")
def get_sweep(study_id: str, services: ServicesDep) -> SweepOut:
    """A sweep: its state, its points with their DSR once finished."""
    with domain_errors():
        return services.sweeps.detail(study_id)
