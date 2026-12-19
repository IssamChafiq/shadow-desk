from __future__ import annotations

from fastapi import APIRouter

from shadowdesk.api.deps import SettingsServiceDep
from shadowdesk.api.schemas.settings import SettingsResponse, SettingsUpdate
from shadowdesk.settings_service import SettingsService

router = APIRouter(tags=["settings"])


def _response(service: SettingsService) -> SettingsResponse:
    effective = service.effective()
    return SettingsResponse(
        schedule=effective.schedule,
        costs=effective.costs,
        features=effective.features,
        sources=service.sources(),
    )


@router.get("/settings", operation_id="getSettings")
def get_settings(service: SettingsServiceDep) -> SettingsResponse:
    """Effective schedule, cost defaults and flags, with the source of each value."""
    return _response(service)


@router.put("/settings", operation_id="updateSettings")
def update_settings(body: SettingsUpdate, service: SettingsServiceDep) -> SettingsResponse:
    """Override whole sections; the worker's scheduler picks the change up on its next tick."""
    service.update({k: v for k, v in body if v is not None})
    return _response(service)
