from __future__ import annotations

from pathlib import Path

import pytest

from shadowdesk.settings import PROJECT_ROOT, Settings


def test_yaml_defaults_match_execution_model_spec() -> None:
    """Cost defaults must be 5 bps / $1 min commission, 2 bps half-spread."""
    costs = Settings().costs
    assert costs.commission_bps == 5.0
    assert costs.commission_min_usd == 1.0
    assert costs.half_spread_bps == 2.0
    assert costs.impact_k == 0.0
    assert costs.rebalance_band == 0.02
    assert costs.borrow_cost_bps_per_year == 50.0


def test_schedule_and_flags_defaults() -> None:
    s = Settings()
    assert s.schedule.timezone == "Europe/Paris"
    assert s.schedule.us_session_run_time == "23:15"
    assert s.schedule.euronext_session_run_time == "18:30"
    assert s.features.ai is False
    assert s.base_currency == "USD"


def test_env_overrides_yaml(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SHADOWDESK_API__PORT", "8123")
    assert Settings().api.port == 8123


def test_relative_var_dir_resolves_against_project_root(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SHADOWDESK_PATHS__VAR_DIR", "var")
    paths = Settings().paths
    assert paths.logs_dir == PROJECT_ROOT / "var" / "logs"
    assert paths.data_dir == PROJECT_ROOT / "var" / "data"


def test_absolute_var_dir_is_kept(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SHADOWDESK_PATHS__VAR_DIR", str(tmp_path))
    assert Settings().paths.results_dir == tmp_path / "results"
