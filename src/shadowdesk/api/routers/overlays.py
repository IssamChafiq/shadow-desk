from __future__ import annotations

from fastapi import APIRouter

from shadowdesk.api.schemas.runs import OverlayOut

router = APIRouter(prefix="/overlays", tags=["strategies"])


@router.get("", operation_id="listOverlays")
def list_overlays() -> list[OverlayOut]:
    """Overlay metadata and parameter schemas."""
    return []
