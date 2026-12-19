from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest
from pydantic import ValidationError

from shadowdesk.data.universes import (
    SURVIVORSHIP_WARNING,
    UniverseExistsError,
    UniverseKind,
    UniverseRegistry,
    UniverseSource,
    UniverseSpec,
)
from shadowdesk.settings import CONFIG_DIR

TODAY = dt.date(2026, 12, 18)


@pytest.fixture
def registry(tmp_path: Path) -> UniverseRegistry:
    return UniverseRegistry(CONFIG_DIR / "universes", tmp_path / "universes")


def test_builtin_universes_match_the_spec(registry: UniverseRegistry) -> None:
    by_name = {u.name: u for u in registry.latest()}
    assert set(by_name) == {
        "core_etf_us", "sectors_us", "pairs_candidates", "megacap_us",
        "dual_momentum_us", "risk_parity_us",
    }  # fmt: skip
    assert by_name["dual_momentum_us"].symbols == ["SPY", "EFA", "IEF", "SHY"]
    assert by_name["risk_parity_us"].symbols == ["SPY", "EFA", "TLT", "IEF", "GLD", "DBC"]
    assert by_name["core_etf_us"].symbols == [
        "SPY", "QQQ", "IWM", "EFA", "EEM", "TLT", "IEF", "SHY",
        "LQD", "HYG", "GLD", "SLV", "DBC", "VNQ", "USO",
    ]  # fmt: skip
    assert sorted(by_name["sectors_us"].symbols) == sorted(
        ["XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY"]
    )
    assert by_name["pairs_candidates"].pairs == [
        ("KO", "PEP"), ("EWA", "EWC"), ("GLD", "GDX"), ("XLE", "XOP"), ("V", "MA")
    ]  # fmt: skip
    mega = by_name["megacap_us"]
    assert 25 <= len(mega.symbols) <= 35 and mega.selection_date is not None
    assert all(u.source is UniverseSource.BUILTIN for u in by_name.values())


def test_survivorship_warning_on_stock_universes(registry: UniverseRegistry) -> None:
    by_name = {u.name: u for u in registry.latest()}
    assert by_name["core_etf_us"].survivorship_warning is None
    assert by_name["megacap_us"].survivorship_warning == SURVIVORSHIP_WARNING
    assert by_name["pairs_candidates"].survivorship_warning == SURVIVORSHIP_WARNING


def spec(**overrides: object) -> UniverseSpec:
    data: dict[str, object] = {"name": "my_etfs", "kind": "etf", "symbols": ["spy", "TLT"]}
    data.update(overrides)
    return UniverseSpec.model_validate(data)


def test_create_and_version(registry: UniverseRegistry, tmp_path: Path) -> None:
    v1 = registry.create_version(spec(), TODAY)
    assert (v1.version, v1.symbols, v1.source) == (1, ["SPY", "TLT"], UniverseSource.USER)
    assert (tmp_path / "universes" / "my_etfs.v1.yaml").is_file()
    with pytest.raises(UniverseExistsError):
        registry.create_version(spec(), TODAY)
    v2 = registry.create_version(spec(symbols=["SPY", "TLT", "GLD"]), TODAY)
    assert v2.version == 2
    assert registry.get("my_etfs").version == 2
    assert registry.get("my_etfs", 1).symbols == ["SPY", "TLT"]
    with pytest.raises(KeyError):
        registry.get("my_etfs", 3)


def test_new_version_of_a_builtin_goes_to_user_dir(registry: UniverseRegistry) -> None:
    core = registry.get("core_etf_us")
    v2 = registry.create_version(spec(name="core_etf_us", symbols=[*core.symbols, "AGG"]), TODAY)
    assert v2.version == 2 and v2.source is UniverseSource.USER
    assert registry.get("core_etf_us", 1).source is UniverseSource.BUILTIN


@pytest.mark.parametrize(
    "overrides",
    [
        {"name": "Bad Name"},
        {"symbols": []},
        {"symbols": ["SPY", "spy"]},
        {"symbols": ["../x"]},
        {"pairs": [["SPY", "QQQ"]]},
        {"kind": "stock"},  # needs selection_date
        {"unexpected": 1},
    ],
)
def test_invalid_specs(overrides: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        spec(**overrides)


def test_stock_universe_with_selection_date() -> None:
    s = spec(kind="stock", selection_date="2026-12-18")
    assert s.kind is UniverseKind.STOCK


def test_mismatched_file_is_rejected(tmp_path: Path) -> None:
    user = tmp_path / "u"
    user.mkdir()
    (user / "other.v1.yaml").write_text(
        "name: something\nversion: 1\ncreated: 2026-12-18\nkind: etf\nsymbols: [SPY]\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="do not match"):
        UniverseRegistry(tmp_path / "none", user).all_versions()
