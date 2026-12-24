from __future__ import annotations

from fastapi import APIRouter, status

from shadowdesk.api.deps import ServicesDep, domain_errors
from shadowdesk.api.schemas.runs import StudyAccepted
from shadowdesk.validation.models import WalkForwardOut, WalkForwardRequest

router = APIRouter(prefix="/walkforward", tags=["walkforward"])


@router.post("", operation_id="createWalkForward", status_code=status.HTTP_202_ACCEPTED)
def create_walk_forward(request: WalkForwardRequest, services: ServicesDep) -> StudyAccepted:
    """Queue a walk-forward of a stored run; every distinct parameter set is a trial."""
    with domain_errors():
        study = services.walk_forward.submit(request)
    return StudyAccepted.model_validate(study, from_attributes=True)


@router.get("/{study_id}", operation_id="getWalkForward")
def get_walk_forward(study_id: str, services: ServicesDep) -> WalkForwardOut:
    """A walk-forward: its state, windows and stitched out-of-sample curve once finished."""
    with domain_errors():
        return services.walk_forward.detail(study_id)
