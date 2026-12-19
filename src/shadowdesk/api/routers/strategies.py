from __future__ import annotations

from fastapi import APIRouter, HTTPException, status
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError

from shadowdesk.api.deps import DataServiceDep
from shadowdesk.api.schemas.runs import EngineParity, StrategyOut
from shadowdesk.api.schemas.strategies import (
    PairScreenOut,
    PairsScreenOut,
    PairsScreenRequest,
    finite,
)
from shadowdesk.runs.pairs import PairsScreenError, screen_pairs
from shadowdesk.strategies.sdk import UnknownStrategyError, get_strategy, list_strategies
from shadowdesk.strategies.stat_arb.pairs_coint import PairsCointParams

router = APIRouter(prefix="/strategies", tags=["strategies"])


#: Same for every strategy until the parity suite runs other engines.
PARITY = [
    EngineParity(
        engine="reference",
        status="exact",
        note="The reference engine defines the expected result.",
    ),
    EngineParity(engine="backtrader", status="pending", note="Not available yet."),
    EngineParity(engine="nautilus", status="pending", note="Not available yet."),
]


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
        rules_md=meta.rules_md,
        failure_modes=meta.failure_modes,
        params_schema=strategy.Params.model_json_schema(),
        default_params=strategy.Params().model_dump(mode="json"),
        parity=PARITY,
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


def _field_error(field: str, message: str) -> RequestValidationError:
    return RequestValidationError([{"loc": ("body", field), "msg": message, "type": "value_error"}])


@router.post("/pairs_coint/screen", operation_id="screenPairs")
def screen(body: PairsScreenRequest, data: DataServiceDep) -> PairsScreenOut:
    """Which candidate pairs pass the cointegration screen on a session, and why.

    The same test the ``pairs_coint`` strategy runs every session: Engle-Granger
    p-value, half-life and z-score on the last ``formation`` sessions.
    """
    try:
        params = PairsCointParams.model_validate(body.params)
    except ValidationError as exc:
        raise RequestValidationError(
            [
                {"loc": ("body", "params", *e["loc"]), "msg": e["msg"], "type": e["type"]}
                for e in exc.errors(include_url=False)
            ]
        ) from exc
    if (body.universe is None) == (body.pairs is None):
        raise _field_error("universe", "give exactly one of universe or pairs")
    if body.universe is not None:
        try:
            pairs = list(data.universes.get(body.universe).pairs)
        except KeyError as exc:
            raise _field_error("universe", str(exc.args[0])) from exc
        if not pairs:
            raise _field_error("universe", f"{body.universe} has no candidate pairs")
    else:
        try:
            pairs = PairsCointParams.model_validate({"pairs": body.pairs}).pairs
        except ValidationError as exc:
            raise _field_error("pairs", exc.errors()[0]["msg"]) from exc
    try:
        result = screen_pairs(data, pairs, params, body.as_of)
    except PairsScreenError as exc:
        raise _field_error(exc.field, exc.message) from exc
    return PairsScreenOut(
        as_of=result.as_of,
        formation=result.formation,
        universe=body.universe,
        pairs=[
            PairScreenOut(
                y=s.y,
                x=s.x,
                passed=s.passed,
                reasons=s.reasons,
                pvalue=finite(s.pvalue),
                tstat=finite(s.tstat),
                beta=finite(s.beta),
                half_life=finite(s.half_life),
                zscore=finite(s.zscore),
                sessions=s.sessions,
            )
            for s in result.screens
        ],
    )
