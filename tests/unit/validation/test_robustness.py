"""A robustness analysis from request to stored result: exact variations, honest warnings."""

from __future__ import annotations

import itertools
import math
from collections.abc import Iterator
from typing import Any

import numpy as np
import pytest
from sqlalchemy import func, select

from _support.grid import Sink, build_market, single
from shadowdesk.analytics.drawdowns import max_drawdown
from shadowdesk.core.config import RunConfig
from shadowdesk.core.execution import ExecutionConfig
from shadowdesk.db.models import TrialRow
from shadowdesk.jobs.handlers import execute_job
from shadowdesk.jobs.models import JobCancelledError, JobState, Lane
from shadowdesk.runs.service import RunSetupError
from shadowdesk.services import Services
from shadowdesk.validation import robustness
from shadowdesk.validation.evaluate import EvaluationStoppedError, Evaluator
from shadowdesk.validation.models import RobustnessRequest, RobustnessResult, SensitivityPoint


@pytest.fixture
def services() -> Iterator[Services]:
    built = build_market()
    yield built
    built.close()


def _run(services: Services, config: RunConfig) -> str:
    return str(services.runs.run_job(config, Sink())["run_id"])


@pytest.fixture
def run_id(services: Services) -> str:
    return _run(services, single())


def _analyse(services: Services, run_id: str, paths: int = 200) -> RobustnessResult:
    study = services.robustness.submit(RobustnessRequest(run_id=run_id, paths=paths))
    job = services.queue.claim(Lane.STUDY, "w")
    assert job is not None
    assert execute_job(services, job.id, job.kind, job.payload) is JobState.SUCCEEDED
    result = services.studies.result(study.study_id, RobustnessResult)
    assert result is not None
    return result


def _stored_equity(services: Services, run_id: str) -> np.ndarray[Any, Any]:
    return services.runs.store.table(run_id, "equity")["equity"].to_numpy()


def _replace_config(services: Services, run_id: str, **update: Any) -> None:
    record = services.runs.store.load(run_id)
    other = record.model_copy(update={"config": record.config.model_copy(update=update)})
    path = services.runs.store.path(run_id) / "run.json"
    path.write_text(other.model_dump_json(), encoding="utf-8", newline="\n")


def _tamper_equity(services: Services, run_id: str) -> None:
    table = services.runs.store.table(run_id, "equity")
    table = table.with_columns(table["equity"] + 0.01)
    table.write_parquet(services.runs.store.path(run_id) / "equity.parquet")


def _rerun_warnings(result: RobustnessResult) -> list[str]:
    marks = ("base run", "data changed", "differs slightly")
    return [w for w in result.warnings if any(m in w for m in marks)]


def _measured(point: SensitivityPoint) -> tuple[float | None, ...]:
    return point.sharpe, point.cagr, point.max_drawdown


def _trial_count(services: Services) -> int:
    with services.trials.db.read() as conn:
        return int(conn.execute(select(func.count()).select_from(TrialRow.__table__)).scalar_one())


def test_the_whole_study_agrees_with_the_stored_run(services: Services, run_id: str) -> None:
    before = _trial_count(services)
    result = _analyse(services, run_id)
    record = services.runs.store.load(run_id)
    stored = record.metrics
    assert services.studies.list()[0].label == "Robustness of sma_cross on FAKEA, FAKEB"
    assert _trial_count(services) == before == 1
    assert _rerun_warnings(result) == []

    assert result.bootstrap is not None and result.bootstrap.paths == 200
    for name in ("cagr", "sharpe", "max_drawdown"):
        interval = getattr(result.bootstrap, name)
        assert interval.estimate == pytest.approx(getattr(stored, name), rel=1e-9), name
        assert interval.low < interval.high, name

    assert [(p.factor, p.shift, p.error) for p in result.costs] == [
        (f, None, None) for f in (0, 1, 2, 3)
    ]
    assert {p.start for p in result.costs} == {record.first_session}
    assert _measured(result.costs[1]) == (stored.sharpe, stored.cagr, stored.max_drawdown)

    sessions = services.runs.store.table(run_id, "equity")["session"].to_list()
    assert [(p.shift, p.factor, p.error) for p in result.starts] == [
        (s, None, None) for s in range(0, 61, 5)
    ]
    assert [p.start for p in result.starts] == sessions[0:61:5]
    assert result.common_start == sessions[60]

    equity = _stored_equity(services, run_id)
    returns = equity[60:] / equity[59:-1] - 1.0
    curve = np.concatenate(([1.0], np.cumprod(1.0 + returns)))
    first = result.starts[0]
    assert first.cagr == pytest.approx(curve[-1] ** (252 / len(returns)) - 1.0, rel=1e-12)
    assert first.sharpe == pytest.approx(
        returns.mean() / returns.std(ddof=1) * math.sqrt(252), rel=1e-12
    )
    assert first.max_drawdown == pytest.approx(max_drawdown(curve), rel=1e-12)


def test_the_latest_start_is_measured_from_its_initial_capital(
    services: Services, run_id: str
) -> None:
    result = _analyse(services, run_id)
    assert result.common_start is not None
    _, config = services.robustness.base_config(RobustnessRequest(run_id=run_id))
    late = services.runs.execute(
        services.runs.prepare(config.model_copy(update={"start": result.common_start}))
    )
    last = result.starts[-1]
    assert last.start == result.common_start
    assert last.sharpe == pytest.approx(late.metrics.sharpe, rel=1e-12)
    assert last.cagr == pytest.approx(late.metrics.cagr, rel=1e-12)
    assert last.max_drawdown == pytest.approx(late.metrics.max_drawdown, rel=1e-12)


def test_more_costs_never_raise_the_result(services: Services) -> None:
    execution = ExecutionConfig(rebalance_band=0.0, fractional_shares=True)
    run_id = _run(
        services, single(strategy="risk_parity", params={}, execution=execution, end="2024-03-28")
    )
    result = _analyse(services, run_id)
    cagrs = [p.cagr for p in result.costs]
    assert None not in cagrs
    assert all(a > b for a, b in itertools.pairwise(cagrs))  # type: ignore[operator]


def test_every_cost_is_scaled_and_the_cash_rate_is_not() -> None:
    execution = ExecutionConfig(
        commission_bps=4,
        commission_min=2,
        half_spread_bps=3,
        impact_k=0.5,
        borrow_cost_bps_per_year=60,
        margin_spread_bps_per_year=90,
        cash_rate_annual=0.04,
    )
    config = single(execution=execution)
    scaled = robustness._scaled(config, 3).execution
    assert scaled == ExecutionConfig(
        commission_bps=12,
        commission_min=6,
        half_spread_bps=9,
        impact_k=1.5,
        borrow_cost_bps_per_year=180,
        margin_spread_bps_per_year=270,
        cash_rate_annual=0.04,
    )
    assert robustness._scaled(config, 1) is config


def test_a_cost_above_the_maximum_is_an_error_point_only(services: Services) -> None:
    run_id = _run(services, single(execution=ExecutionConfig(half_spread_bps=200)))
    result = _analyse(services, run_id)
    assert [p.error is None for p in result.costs] == [True, True, True, False]
    refused = result.costs[3]
    assert "3 times" in (refused.error or "") and "half_spread_bps" in (refused.error or "")
    assert _measured(refused) == (None, None, None)
    assert len(result.starts) == 13 and result.bootstrap is not None


def test_a_run_without_costs_says_that_scaling_changes_nothing(services: Services) -> None:
    free = ExecutionConfig(
        commission_bps=0,
        commission_min=0,
        half_spread_bps=0,
        borrow_cost_bps_per_year=0,
        margin_spread_bps_per_year=0,
    )
    result = _analyse(services, _run(services, single(execution=free)))
    assert any("changes nothing" in w for w in result.warnings)
    assert len({_measured(p) for p in result.costs}) == 1


def test_a_flat_run_has_no_bootstrap_and_no_crash(services: Services) -> None:
    # half of the account per symbol is inside a band of 100 %: nothing is ever bought
    never_trades = single(
        strategy="buy_and_hold", params={}, execution=ExecutionConfig(rebalance_band=1.0)
    )
    run_id = _run(services, never_trades)
    assert set(_stored_equity(services, run_id)) == {100_000.0}
    result = _analyse(services, run_id)
    assert result.bootstrap is None
    assert any("No bootstrap" in w and "flat" in w for w in result.warnings)
    assert [p.cagr for p in result.costs] == [0.0] * 4
    assert [(p.sharpe, p.cagr) for p in result.starts] == [(None, 0.0)] * 13


def test_the_same_seed_gives_the_same_intervals(services: Services, run_id: str) -> None:
    first = _analyse(services, run_id).bootstrap
    assert _analyse(services, run_id).bootstrap == first
    _replace_config(services, run_id, seed=1)
    other = _analyse(services, run_id).bootstrap
    assert other is not None and first is not None and other != first


def test_a_short_run_skips_the_start_dates_only(services: Services) -> None:
    result = _analyse(services, _run(services, single(end="2023-06-30")))
    assert result.starts == [] and result.common_start is None
    (warning,) = [w for w in result.warnings if "Start dates" in w]
    assert " 64 sessions" in warning
    assert result.bootstrap is not None and all(p.sharpe is not None for p in result.costs)


@pytest.mark.parametrize("broken", ["bootstrap", "evaluator"])
def test_a_failing_part_leaves_the_others(
    services: Services, run_id: str, monkeypatch: pytest.MonkeyPatch, broken: str
) -> None:
    real = Evaluator.run
    calls: list[int] = []

    def fail_first(self: Evaluator, *args: Any, **kwargs: Any) -> Any:
        calls.append(1)
        if len(calls) == 1:
            self.warnings = ["seen before the failure"]
            raise RuntimeError("boom")
        return real(self, *args, **kwargs)

    def fail(*args: Any, **kwargs: Any) -> None:
        raise RunSetupError("end", "boom")

    if broken == "bootstrap":
        monkeypatch.setattr(robustness, "bootstrap_intervals", fail)
    else:
        monkeypatch.setattr(Evaluator, "run", fail_first)
    result = _analyse(services, run_id)
    failed = "The bootstrap" if broken == "bootstrap" else "The cost sensitivity"
    assert f"{failed} could not be computed: boom" in result.warnings
    assert (result.bootstrap is None) == (broken == "bootstrap")
    assert len(result.costs) == (4 if broken == "bootstrap" else 0)
    assert len(result.starts) == 13
    assert ("seen before the failure" in result.warnings) == (broken == "evaluator")


@pytest.mark.parametrize("stopped", ["between", "inside"])
def test_a_cancel_ends_the_analysis(
    services: Services, run_id: str, monkeypatch: pytest.MonkeyPatch, stopped: str
) -> None:
    study = services.robustness.submit(RobustnessRequest(run_id=run_id, paths=100))
    sink = Sink()
    real = robustness.bootstrap_intervals

    def cancel(*args: Any, **kwargs: Any) -> Any:
        if stopped == "between":
            sink.cancel = True
            return real(*args, **kwargs)
        raise EvaluationStoppedError([])

    monkeypatch.setattr(robustness, "bootstrap_intervals", cancel)
    with pytest.raises(JobCancelledError):
        services.robustness.run_job({"study_id": study.study_id}, sink)
    assert services.studies.result(study.study_id, RobustnessResult) is None
    assert sink.fractions in ([], [0.1])


@pytest.mark.parametrize("changed", [True, False])
def test_a_rerun_that_differs_is_reported(
    services: Services, run_id: str, monkeypatch: pytest.MonkeyPatch, changed: bool
) -> None:
    _tamper_equity(services, run_id)
    monkeypatch.setattr(services.runs, "snapshot_changed", lambda record: changed)
    (warning,) = _rerun_warnings(_analyse(services, run_id))
    assert ("data changed" if changed else "differs slightly") in warning


def test_changed_data_without_a_changed_curve_is_silent(
    services: Services, run_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(services.runs, "snapshot_changed", lambda record: True)
    assert _rerun_warnings(_analyse(services, run_id)) == []


def test_changed_data_is_reported_when_the_rerun_fails(
    services: Services, run_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(Evaluator, "run", fail)
    monkeypatch.setattr(services.runs, "snapshot_changed", lambda record: True)
    (warning,) = _rerun_warnings(_analyse(services, run_id))
    assert "data changed" in warning


def test_a_failing_comparison_keeps_the_cost_points(
    services: Services, run_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(record: object) -> bool:
        raise OSError("no data")

    _tamper_equity(services, run_id)
    monkeypatch.setattr(services.runs, "snapshot_changed", fail)
    result = _analyse(services, run_id)
    assert "The comparison with the stored run could not be computed: no data" in result.warnings
    assert len(result.costs) == 4 and len(result.starts) == 13


def test_a_run_of_another_engine_is_reported(
    services: Services, run_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _replace_config(services, run_id, engine="nautilus")
    _tamper_equity(services, run_id)
    (warning,) = _rerun_warnings(_analyse(services, run_id))
    assert "nautilus engine" in warning and "reference engine" in warning
    # changed data is a second reason, not to be blamed on the engine
    monkeypatch.setattr(services.runs, "snapshot_changed", lambda record: True)
    engine, data = _rerun_warnings(_analyse(services, run_id))
    assert "nautilus engine" in engine and "data changed" in data


def test_a_lost_account_has_no_start_figures(services: Services, run_id: str) -> None:
    _, config = services.robustness.base_config(RobustnessRequest(run_id=run_id))
    sessions = services.runs.prepare(config).sessions
    record = services.runs.store.load(run_id)
    result = robustness.EvalResult(
        0, "", record.metrics, sessions, [100] + [0] * (len(sessions) - 1), None
    )
    point = robustness._start_point(config, sessions[0], 0, result, sessions[60])
    assert _measured(point) == (None, None, None) and "lost" in (point.error or "")
