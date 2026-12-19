"""RunConfig: validation and a hash that stays stable across releases."""

from __future__ import annotations

import datetime as dt

from shadowdesk.core.config import RunConfig
from shadowdesk.core.execution import ExecutionConfig

#: The hash this exact config had when it was first recorded.
M4_HASH = "4ceb1bea8339d08c8510504f456e437f2b0b32dd8e2788f02dcf14884681a685"


def base(**overrides: object) -> RunConfig:
    return RunConfig.model_validate(
        {
            "strategy": "sma_cross",
            "universe": "core_etf_us",
            "start": dt.date(2007, 1, 1),
            "end": dt.date(2026, 12, 18),
        }
        | overrides
    )


def test_hash_of_a_config_that_ignores_new_fields_is_unchanged_since_m4() -> None:
    assert base().config_hash() == M4_HASH


def test_new_fields_change_the_hash_once_they_are_used() -> None:
    levered = base(execution=ExecutionConfig(margin_spread_bps_per_year=250))
    assert levered.config_hash() != M4_HASH
