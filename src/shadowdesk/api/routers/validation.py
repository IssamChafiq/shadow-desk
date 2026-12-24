from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, status

from shadowdesk.api.deps import ServicesDep, domain_errors
from shadowdesk.api.schemas.runs import StudyAccepted
from shadowdesk.validation.models import RobustnessOut, RobustnessRequest, StudyOut
from shadowdesk.validation.studies import StudyKind

router = APIRouter(prefix="/validation", tags=["validation"])


@router.post("/bootstrap", operation_id="createRobustness", status_code=status.HTTP_202_ACCEPTED)
def create_robustness(request: RobustnessRequest, services: ServicesDep) -> StudyAccepted:
    """Queue the robustness analysis of a stored run (bootstrap, costs, start date)."""
    with domain_errors():
        study = services.robustness.submit(request)
    return StudyAccepted.model_validate(study, from_attributes=True)


# Declared before ``/{study_id}``, which would otherwise take "studies" for an id.
@router.get("/studies", operation_id="listStudies")
def list_studies(
    services: ServicesDep,
    kind: StudyKind | None = None,
    run_id: Annotated[str | None, Query(description="Studies started from this run.")] = None,
    limit: int = Query(default=50, ge=1, le=200),
) -> list[StudyOut]:
    """Sweeps, walk-forwards and robustness analyses, newest first."""
    studies = services.studies.list(kind=kind, base_run_id=run_id, limit=limit)
    return [StudyOut.of(s) for s in studies]


@router.get("/{study_id}", operation_id="getRobustness")
def get_robustness(study_id: str, services: ServicesDep) -> RobustnessOut:
    """A robustness analysis: its state and, once finished, its result."""
    with domain_errors():
        return services.robustness.detail(study_id)
