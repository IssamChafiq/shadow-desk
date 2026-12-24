"""The engine registry: what is listed, what is refused, and what gets imported."""

from __future__ import annotations

import datetime as dt
import subprocess
import sys

import pytest

from shadowdesk.core.config import EngineName, RunConfig
from shadowdesk.core.execution import ExecutionConfig
from shadowdesk.data.schema import PriceBasis
from shadowdesk.engines import registry
from shadowdesk.engines.registry import (
    engine_limits,
    get_engine,
    is_installed,
    list_engines,
    unsupported_reason,
)

#: The hash this config had before a run could name an engine.
M4_HASH = "4ceb1bea8339d08c8510504f456e437f2b0b32dd8e2788f02dcf14884681a685"
OTHERS: list[EngineName] = ["backtrader", "nautilus"]


def _config(**overrides: object) -> RunConfig:
    base: dict[str, object] = {
        "strategy": "sma_cross",
        "universe": "core_etf_us",
        "start": dt.date(2007, 1, 1),
        "end": dt.date(2026, 12, 18),
    }
    return RunConfig.model_validate(base | overrides)


def test_the_reference_engine_stays_the_default_and_keeps_its_hashes() -> None:
    assert _config().engine == "reference"
    assert _config().config_hash() == _config(engine="reference").config_hash() == M4_HASH
    assert _config(engine="backtrader").config_hash() != M4_HASH


def test_engines_are_listed_and_built_by_name() -> None:
    assert [(e.name, e.label) for e in list_engines()] == [
        ("reference", "Reference"),
        ("backtrader", "Backtrader"),
        ("nautilus", "NautilusTrader"),
    ]
    for info in list_engines():
        if is_installed(info.name):
            assert get_engine(info.name).name == info.name


def test_a_missing_library_means_not_installed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(registry, "find_spec", lambda name: None)
    assert [is_installed(e.name) for e in list_engines()] == [True, False, False]


@pytest.mark.parametrize("name", OTHERS)
def test_outside_engines_refuse_raw_prices_and_fractional_shares(name: EngineName) -> None:
    whole, fractions = ExecutionConfig(), ExecutionConfig(fractional_shares=True)
    assert unsupported_reason(name, PriceBasis.ADJUSTED, whole) is None
    raw = unsupported_reason(name, PriceBasis.RAW_WITH_ACTIONS, whole)
    assert raw is not None and "adjusted prices only" in raw
    part = unsupported_reason(name, PriceBasis.ADJUSTED, fractions)
    assert part is not None and "whole shares only" in part
    assert engine_limits(name) == ["Adjusted prices only", "Whole shares only"]


def test_the_reference_engine_refuses_nothing() -> None:
    fractions = ExecutionConfig(fractional_shares=True)
    assert unsupported_reason("reference", PriceBasis.RAW_WITH_ACTIONS, fractions) is None
    assert engine_limits("reference") == []


def test_listing_engines_and_loading_the_api_import_no_engine_library() -> None:
    code = (
        "import sys\n"
        "import shadowdesk.api.main\n"
        "from shadowdesk.engines import registry\n"
        "[registry.is_installed(e.name) for e in registry.list_engines()]\n"
        "libraries = {'backtrader', 'nautilus_trader'}\n"
        "loaded = sorted(libraries & {m.split('.')[0] for m in sys.modules})\n"
        "sys.exit(', '.join(loaded) or 0)\n"
    )
    done = subprocess.run(  # noqa: S603 - our own interpreter and code
        [sys.executable, "-c", code], capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stderr
