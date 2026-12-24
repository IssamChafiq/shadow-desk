from __future__ import annotations

from fastapi import APIRouter

from shadowdesk.api.deps import ServicesDep, SettingsServiceDep, domain_errors
from shadowdesk.api.schemas.settings import SettingsResponse, SettingsUpdate
from shadowdesk.settings_service import SettingsService

router = APIRouter(tags=["settings"])


def _response(service: SettingsService) -> SettingsResponse:
    effective = service.effective()
    return SettingsResponse(
        schedule=effective.schedule,
        costs=effective.costs,
        features=effective.features,
        vault=effective.vault,
        sources=service.sources(),
    )


@router.get("/settings", operation_id="getSettings")
def get_settings(service: SettingsServiceDep) -> SettingsResponse:
    """Effective schedule, cost defaults, flags and vault period, with the source of each value."""
    return _response(service)


@router.put("/settings", operation_id="updateSettings")
def update_settings(
    body: SettingsUpdate, service: SettingsServiceDep, services: ServicesDep
) -> SettingsResponse:
    """Override whole sections; the worker's scheduler picks the change up on its next tick."""
    if body.vault is not None:
        # Checked before anything is stored: a refused vault period keeps every section.
        with domain_errors():
            services.vault.check_update(body.vault)
    service.update({k: v for k, v in body if v is not None})
    return _response(service)
