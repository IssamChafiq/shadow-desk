from __future__ import annotations

from fastapi import APIRouter

from shadowdesk.api.deps import ServicesDep, domain_errors
from shadowdesk.api.schemas.runs import UnlockRequest
from shadowdesk.validation.models import VaultOut

router = APIRouter(prefix="/vault", tags=["vault"])


@router.get("", operation_id="getVault")
def get_vault(services: ServicesDep) -> VaultOut:
    """The hold-out period, whether it is locked and the log of unlocks."""
    return services.vault.state()


@router.post("/unlock", operation_id="unlockVault")
def unlock_vault(request: UnlockRequest, services: ServicesDep) -> VaultOut:
    """Open the vault for good; the period and the reason are logged."""
    with domain_errors():
        return services.vault.unlock(request.reason)
