from __future__ import annotations

from fastapi import APIRouter, HTTPException, status

from shadowdesk.api.schemas.runs import StrategyOut
from shadowdesk.strategies.sdk import UnknownStrategyError, get_strategy, list_strategies

router = APIRouter(prefix="/strategies", tags=["strategies"])


def _out(strategy_id: str) -> StrategyOut:
    strategy = get_strategy(strategy_id)
    meta = strategy.meta
    return StrategyOut(
        id=meta.id,
        name=meta.name,
        family=meta.family,
        summary=meta.summary,
        rationale_md=meta.rationale_md,
        references=meta.references,
        data_requirements=meta.data_requirements,
        default_universe=meta.default_universe,
        can_short=meta.can_short,
        params_schema=strategy.Params.model_json_schema(),
        default_params=strategy.Params().model_dump(mode="json"),
    )


@router.get("", operation_id="listStrategies")
def list_all() -> list[StrategyOut]:
    """Registered strategies with their rationale, references and parameter schema."""
    return [_out(meta.id) for meta in list_strategies()]


@router.get("/{strategy_id}", operation_id="getStrategy")
def get_one(strategy_id: str) -> StrategyOut:
    try:
        return _out(strategy_id)
    except UnknownStrategyError as exc:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, detail=f"unknown strategy {strategy_id}"
        ) from exc
