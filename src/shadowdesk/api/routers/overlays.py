from __future__ import annotations

from fastapi import APIRouter

from shadowdesk.api.schemas.runs import OverlayOut, PresetOut
from shadowdesk.strategies.overlays.sdk import get_overlay
from shadowdesk.strategies.overlays.sdk import list_overlays as overlay_metas
from shadowdesk.strategies.presets import PRESETS

router = APIRouter(tags=["strategies"])


@router.get("/overlays", operation_id="listOverlays")
def list_overlays() -> list[OverlayOut]:
    """Overlays in stage order, with rationale, rules and parameter schemas."""
    out: list[OverlayOut] = []
    for meta in overlay_metas():
        overlay = get_overlay(meta.id)
        out.append(
            OverlayOut(
                id=meta.id,
                name=meta.name,
                stage=meta.stage,
                summary=meta.summary,
                rationale_md=meta.rationale_md,
                rules_md=meta.rules_md,
                references=meta.references,
                path_dependent=meta.path_dependent,
                params_schema=overlay.Params.model_json_schema(),
                default_params=overlay.Params().model_dump(mode="json"),
            )
        )
    return out


@router.get("/presets", operation_id="listPresets")
def list_presets() -> list[PresetOut]:
    """Ready-made runs for the Lab, such as the Desk Stack."""
    return [PresetOut.model_validate(p.model_dump()) for p in PRESETS]
