from __future__ import annotations

from typing import ClassVar

import pytest
from pydantic import BaseModel, ValidationError

from _support.strategies import SCRIPTED_META, ScriptedStrategy
from shadowdesk.strategies.sdk import (
    Reference,
    Strategy,
    StrategyMeta,
    UnknownStrategyError,
    get_strategy,
    list_strategies,
    params_as,
    register_strategy,
    strategy_ids,
)


def test_registry_lists_the_v1_strategies_with_their_metadata() -> None:
    assert {"sma_cross", "buy_and_hold"} <= set(strategy_ids())
    for meta in list_strategies():
        words = len(meta.rationale_md.split())
        assert 100 <= words <= 250, meta.id
        assert meta.references and all(
            r.link is None or r.link.startswith("https://") for r in meta.references
        )
    assert isinstance(get_strategy("sma_cross"), Strategy)
    assert get_strategy("sma_cross") is not get_strategy("sma_cross")  # fresh instances
    with pytest.raises(UnknownStrategyError):
        get_strategy("nope")


def test_registration_rules() -> None:
    short = SCRIPTED_META.model_copy(update={"id": "too_short", "rationale_md": "one two"})

    class Short(ScriptedStrategy):
        meta: ClassVar[StrategyMeta] = short

    with pytest.raises(ValueError, match="rationale has 2 words"):
        register_strategy(Short)

    class Clash(ScriptedStrategy):
        meta: ClassVar[StrategyMeta] = SCRIPTED_META.model_copy(update={"id": "sma_cross"})

    with pytest.raises(ValueError, match="registered twice"):
        register_strategy(Clash)


def test_meta_validation_and_params_as() -> None:
    with pytest.raises(ValidationError):
        StrategyMeta(
            id="Bad Id",
            name="x",
            family="trend",
            summary="x",
            rationale_md="x",
            references=[Reference(authors="a", year=2000, title="t")],
            data_requirements=[],
            default_universe="x",
        )

    class P(BaseModel):
        pass

    class Q(BaseModel):
        pass

    assert isinstance(params_as(P(), P), P)
    with pytest.raises(TypeError, match="expected Q"):
        params_as(P(), Q)
