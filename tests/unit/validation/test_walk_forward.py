"""Walk-forward: windows, choices made on the past only, one continuous account."""

from __future__ import annotations

import datetime as dt
import math
from collections.abc import Iterator, Sequence
from typing import Any

import numpy as np
import polars as pl
import pytest
from sqlalchemy import select

from _support.grid import LAST, Sink, build_market, single
from shadowdesk.analytics.metrics import Metrics, daily_returns, sharpe_ratio
from shadowdesk.core.dataview import MarketPanel
from shadowdesk.data.calendars import sessions_in_range
from shadowdesk.db.models import TrialRow
from shadowdesk.jobs.handlers import execute_job
from shadowdesk.jobs.models import JobCancelledError, JobState, Lane
from shadowdesk.runs.service import RunSetupError
from shadowdesk.services import Services
from shadowdesk.validation import walk_forward
from shadowdesk.validation.evaluate import EvalResult, EvalTask, Evaluator
from shadowdesk.validation.models import ParamAxis, WalkForwardRequest, WalkForwardResult
from shadowdesk.validation.studies import Study
from shadowdesk.validation.walk_forward import Window, windows

D = dt.date
START = D(2019, 12, 16)  # leaves a short third out-of-sample window


# ------------------------------------------------------------------------- windows


def _windows(start: dt.date, end: dt.date, **over: Any) -> list[Window]:
    options: dict[str, Any] = {"in_sample_years": 2, "out_of_sample_years": 1, "anchored": False}
    return windows(sessions_in_range("XNYS", start, end), **(options | over))


def test_rolling_and_anchored_windows_by_hand() -> None:
    # 2018-01-01, 2022-01-01 and the like are holidays or weekends
    rolling = _windows(D(2018, 1, 2), D(2021, 12, 31))
    assert rolling == [
        Window(0, D(2018, 1, 2), D(2019, 12, 31), D(2020, 1, 2), D(2020, 12, 31)),
        Window(1, D(2019, 1, 2), D(2020, 12, 31), D(2021, 1, 4), D(2021, 12, 31)),
    ]
    anchored = _windows(D(2018, 1, 2), D(2021, 12, 31), anchored=True)
    assert [w.in_sample_start for w in anchored] == [D(2018, 1, 2)] * 2
    assert [w.in_sample_end for w in anchored] == [w.in_sample_end for w in rolling]
    assert [w.out_of_sample_end for w in anchored] == [w.out_of_sample_end for w in rolling]


def test_a_short_tail_is_kept_from_63_sessions() -> None:
    days = sessions_in_range("XNYS", D(2018, 1, 2), D(2021, 12, 31))
    first = days.index(D(2021, 1, 4))
    options: dict[str, Any] = {"in_sample_years": 2, "out_of_sample_years": 1, "anchored": False}
    kept = windows(days[: first + 63], **options)
    assert len(kept) == 2 and kept[1].out_of_sample_end == days[first + 62]
    dropped = windows(days[: first + 62], **options)
    assert dropped == kept[:1]
    assert windows([], **options) == []


@pytest.mark.parametrize("anchored", [True, False])
@pytest.mark.parametrize("out_of_sample_years", [1, 2])
@pytest.mark.parametrize("start", [D(2004, 2, 29), D(2005, 7, 1)])
def test_out_of_sample_windows_have_no_gap_and_no_overlap(
    start: dt.date, out_of_sample_years: int, anchored: bool
) -> None:
    days = sessions_in_range("XNYS", start, D(2020, 6, 30))
    found = windows(
        days, in_sample_years=3, out_of_sample_years=out_of_sample_years, anchored=anchored
    )
    assert len(found) > 5
    judged = [
        day
        for w in found
        for day in days[days.index(w.out_of_sample_start) : days.index(w.out_of_sample_end) + 1]
    ]
    first = days.index(found[0].out_of_sample_start)
    assert judged == days[first : first + len(judged)]
    for w in found:
        assert days.index(w.out_of_sample_start) == days.index(w.in_sample_end) + 1


# ------------------------------------------------------------------------- service


@pytest.fixture
def services() -> Iterator[Services]:
    built = build_market()
    yield built
    built.close()


def _request(services: Services, fast: Sequence[int], slow: Sequence[int], **over: Any) -> Any:
    config = over.pop("config", None) or single(start=START)
    record = services.runs.execute(services.runs.prepare(config))
    axes = [
        ParamAxis(path="params.fast", values=list(fast)),
        ParamAxis(path="params.slow", values=list(slow)),
    ]
    options: dict[str, Any] = {"in_sample_years": 2, "out_of_sample_years": 1}
    return WalkForwardRequest(run_id=record.run_id, axes=axes, **(options | over))


def _walk(services: Services, request: WalkForwardRequest) -> tuple[Study, WalkForwardResult]:
    study = services.walk_forward.submit(request)
    job = services.queue.claim(Lane.STUDY, "w")
    assert job is not None
    assert execute_job(services, job.id, job.kind, job.payload) is JobState.SUCCEEDED
    result = services.studies.result(study.study_id, WalkForwardResult)
    assert result is not None
    return services.studies.get(study.study_id), result


def _trials(services: Services) -> list[Any]:
    query = select(TrialRow.__table__).where(TrialRow.source == "walk_forward")
    with services.trials.db.read() as conn:
        return list(conn.execute(query.order_by(TrialRow.id)))


def _fake_in_sample(
    monkeypatch: pytest.MonkeyPatch, sharpes: Sequence[Sequence[float | None]]
) -> None:
    """In-sample results by window and point; out-of-sample runs stay real."""
    real = Evaluator.run

    def run(self: Evaluator, tasks: Sequence[EvalTask], ctx: Any, **kw: Any) -> list[EvalResult]:
        if kw.get("keep_equity"):
            return real(self, tasks, ctx, **kw)
        flat = [value for row in sharpes for value in row]
        return [
            EvalResult(t.key, t.config.config_hash(), Metrics(sharpe=s), [], [], None)
            for t, s in zip(tasks, flat, strict=True)
        ]

    monkeypatch.setattr(Evaluator, "run", run)


def test_choices_come_from_separate_in_sample_runs(services: Services) -> None:
    request = _request(services, [3, 5, 30], [20, 40])
    study, result = _walk(services, request)
    assert study.label == (
        "Walk-forward sma_cross on FAKEA, FAKEB: fast, slow (6 points, 3 windows)"
    )
    assert any("1 of 6 points were refused" in w for w in result.warnings)
    assert len(result.windows) == 3  # the last one is cut short by the data
    assert result.windows[-1].out_of_sample_end == LAST

    pairs = [(3, 20), (3, 40), (5, 20), (5, 40), (30, 40)]
    in_sample: dict[tuple[int, int], list[float]] = {pair: [] for pair in pairs}
    for window in result.windows:
        for fast, slow in pairs:
            config = single(
                params={"fast": fast, "slow": slow},
                start=window.in_sample_start,
                end=window.in_sample_end,
            )
            sharpe = services.runs.execute(services.runs.prepare(config)).metrics.sharpe
            assert sharpe is not None
            in_sample[fast, slow].append(sharpe)
        best = max(pairs, key=lambda pair: in_sample[pair][-1])
        assert window.chosen == {"params.fast": best[0], "params.slow": best[1]}
        assert window.in_sample == in_sample[best][-1]

    # one trial per valid parameter set, not one per window
    trials = _trials(services)
    assert [t.sharpe for t in trials] == [pytest.approx(np.mean(in_sample[p])) for p in pairs]
    prepared = services.runs.prepare(single(params={"fast": 3, "slow": 20}, start=START))
    assert trials[0].config_hash == prepared.config.config_hash()
    assert {(t.research_family, t.source_id) for t in trials} == {
        (study.research_family, study.study_id)
    }

    out = services.walk_forward.detail(study.study_id)
    assert out.trials == services.contexts.for_metrics(study.research_family, result.metrics, False)
    assert out.trials.dsr is not None


def test_one_point_equals_the_chained_separate_runs(services: Services) -> None:
    config = single(start=START, params={"fast": 5, "slow": 20})
    execution = config.execution.model_copy(update={"cash_rate_annual": 0.03})
    config = config.model_copy(update={"execution": execution})
    _, result = _walk(services, _request(services, [5], [20], config=config))
    sessions: list[dt.date] = []
    equity: list[float] = []
    trades = 0
    capital = config.initial_capital
    for window in result.windows:
        own = config.model_copy(
            update={
                "start": window.out_of_sample_start,
                "end": window.out_of_sample_end,
                "initial_capital": capital,
            }
        )
        record = services.runs.execute(services.runs.prepare(own))
        curve = pl.read_parquet(services.runs.store.path(record.run_id) / "equity.parquet")
        sessions += curve["session"].to_list()
        equity += curve["equity"].to_list()
        trades += record.metrics.trades
        assert window.out_of_sample == record.metrics.sharpe
        assert window.out_of_sample_return == pytest.approx(record.metrics.total_return)
        capital = record.final_equity
    assert result.sessions == sessions
    assert result.equity == pytest.approx(equity, abs=0.001)
    assert result.sessions == sessions_in_range("XNYS", sessions[0], sessions[-1])

    returns = daily_returns(np.array(result.equity), config.initial_capital)
    metrics = result.metrics
    assert metrics.sharpe == pytest.approx(sharpe_ratio(returns, 0.03 / 252))
    assert metrics.sessions == len(sessions) and metrics.trades == trades > 0
    assert metrics.turnover is None and metrics.cost_drag is None and metrics.hit_rate is None
    assert metrics.exposure_gross is not None and 0 < metrics.exposure_gross <= 1
    assert result.out_of_sample == metrics.sharpe


def test_the_objective_is_what_is_chosen_and_reported(services: Services) -> None:
    _, result = _walk(services, _request(services, [3, 5], [20, 40], objective="calmar"))
    assert result.out_of_sample == result.metrics.calmar
    window = result.windows[0]
    assert window.chosen is not None
    params = {path.removeprefix("params."): value for path, value in window.chosen.items()}
    config = single(params=params, start=window.in_sample_start, end=window.in_sample_end)
    record = services.runs.execute(services.runs.prepare(config))
    assert window.in_sample == record.metrics.calmar


def test_later_prices_do_not_change_an_earlier_choice(
    services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = _request(services, [3, 5, 10], [20, 40])
    _, before = _walk(services, request)
    cut = before.windows[0].in_sample_end

    def rewritten(symbols: list[str], calendar: str, first: dt.date, last: dt.date) -> MarketPanel:
        """The same market up to ``cut``, another one after it."""
        bars = {}
        actions = {}
        for k, symbol in enumerate(symbols):
            stored = services.data.store.get_bars(symbol, end=last, basis="raw_with_actions")
            n = stored.bars.height
            wave = np.exp(0.4 * np.sin(np.arange(n) / (6.0 + k)))
            factor = pl.when(pl.col("session_date") > cut).then(pl.Series(wave)).otherwise(1.0)
            bars[symbol] = stored.bars.with_columns(
                (pl.col(c) * factor).alias(c) for c in ("open", "high", "low", "close")
            )
            actions[symbol] = stored.actions
        days = sessions_in_range(calendar, first, last)
        return MarketPanel.from_frames(bars, actions, days)

    monkeypatch.setattr(services.runs, "load_panel", rewritten)
    _, after = _walk(services, request)
    assert after.windows[0].chosen == before.windows[0].chosen
    assert after.windows[0].in_sample == before.windows[0].in_sample
    # the rewritten prices were really used
    assert after.windows[0].out_of_sample != before.windows[0].out_of_sample
    assert after.windows[1].in_sample != before.windows[1].in_sample


def test_ties_go_to_the_first_point_and_a_window_without_a_value_stays_in_cash(
    services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = single(start=START)
    execution = config.execution.model_copy(update={"cash_rate_annual": 0.0252})
    config = config.model_copy(update={"execution": execution})
    request = _request(services, [3, 5], [20], config=config)
    _fake_in_sample(monkeypatch, [[None, None], [1.0, 1.0], [None, 2.0]])
    _, result = _walk(services, request)
    cash, tie, only = result.windows
    assert cash.chosen is None and cash.in_sample is None and cash.out_of_sample is None
    assert tie.chosen == {"params.fast": 3, "params.slow": 20}
    assert only.chosen == {"params.fast": 5, "params.slow": 20}
    assert any(w.startswith("Window 1: nothing to choose") for w in result.warnings)
    assert result.in_sample_mean == 1.5

    # in cash the account earns the cash rate, and the next window starts from there
    n = result.sessions.index(tie.out_of_sample_start)
    expected = [config.initial_capital * 1.0001 ** (i + 1) for i in range(n)]
    assert result.equity[:n] == pytest.approx(expected, abs=0.01 * n)
    assert cash.out_of_sample_return == pytest.approx(result.equity[n - 1] / 100_000 - 1)
    assert result.equity[n] == pytest.approx(result.equity[n - 1] * 1.0001, abs=0.02)
    assert [t.sharpe for t in _trials(services)] == [1.0, 1.5]


@pytest.mark.parametrize("sharpe", [-0.5, 0.0, 0.5])
def test_the_ratio_needs_a_positive_in_sample_average(
    services: Services, monkeypatch: pytest.MonkeyPatch, sharpe: float
) -> None:
    request = _request(services, [3], [20])
    _fake_in_sample(monkeypatch, [[sharpe]] * 3)
    _, result = _walk(services, request)
    assert result.in_sample_mean == sharpe and result.out_of_sample is not None
    if sharpe > 0:
        assert result.degradation == result.out_of_sample / sharpe
    else:
        assert result.degradation is None


def test_impossible_requests_are_refused(services: Services) -> None:
    cases = [
        ("start", _request(services, [3], [20], in_sample_years=5)),
        ("axes", _request(services, [30], [20])),
    ]
    for field, request in cases:
        with pytest.raises(RunSetupError) as error:
            services.walk_forward.submit(request)
        assert error.value.field == field
    assert services.studies.list() == []


def test_a_large_grid_is_drawn_and_the_unused_tail_is_told(services: Services) -> None:
    request = _request(services, [3, 4, 5, 6], [20, 40], max_points=2, end=D(2023, 2, 15), seed=4)
    study, result = _walk(services, request)
    assert "(2 points, 1 windows)" in study.label
    assert "2 of the grid's 8 points were drawn at random" in result.warnings
    assert any("sessions are too few for a window" in w for w in result.warnings)
    assert len(_trials(services)) == 2


@pytest.mark.parametrize(("after", "counted"), [(0, 0), (1, 1), (3, 2), (6, 2)])
def test_a_cancelled_walk_forward_counts_what_it_looked_at(
    services: Services, after: int, counted: int
) -> None:
    """Two points in three windows: six in-sample runs, then the out-of-sample ones."""

    class Cancelling(Sink):
        def progress(self, fraction: float, message: str) -> None:
            super().progress(fraction, message)
            self.cancel = len(self.fractions) >= after

    study = services.walk_forward.submit(_request(services, [3, 5], [20]))
    sink = Cancelling()
    sink.cancel = after == 0
    with pytest.raises(JobCancelledError):
        services.walk_forward.run_job({"study_id": study.study_id}, sink)
    assert services.studies.result(study.study_id, WalkForwardResult) is None
    assert len(_trials(services)) == counted


def test_progress_only_moves_forward(services: Services) -> None:
    study = services.walk_forward.submit(_request(services, [3, 5], [20]))
    sink = Sink()
    services.walk_forward.run_job({"study_id": study.study_id}, sink)
    assert sink.fractions == sorted(sink.fractions) and len(sink.fractions) == 9
    assert math.isclose(sink.fractions[-1], 1.0)


def test_a_failed_out_of_sample_run_fails_the_study(
    services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = Evaluator.run

    def run(self: Evaluator, tasks: Sequence[EvalTask], ctx: Any, **kw: Any) -> list[EvalResult]:
        if kw.get("keep_equity"):
            return [EvalResult(0, "", None, [], [], "ZeroDivisionError: boom")]
        return real(self, tasks, ctx, **kw)

    study = services.walk_forward.submit(_request(services, [3], [20]))
    monkeypatch.setattr(Evaluator, "run", run)
    with pytest.raises(RuntimeError, match=r"window 1 failed out of sample .*boom"):
        services.walk_forward.run_job({"study_id": study.study_id}, Sink())
    assert len(_trials(services)) == 1


def test_a_failing_parameter_set_is_told_and_not_counted(
    services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = Evaluator.run

    def run(self: Evaluator, tasks: Sequence[EvalTask], ctx: Any, **kw: Any) -> list[EvalResult]:
        results = real(self, tasks, ctx, **kw)
        if kw.get("keep_equity"):
            return results
        broken = [EvalResult(r.key, r.config_hash, None, [], [], "boom") for r in results]
        return [b if r.key % 2 == 0 else r for r, b in zip(results, broken, strict=True)]

    request = _request(services, [3, 5], [20])
    record = services.runs.store.load(request.run_id)
    other = record.config.model_copy(update={"engine": "nautilus"})
    path = services.runs.store.path(request.run_id) / "run.json"
    text = record.model_copy(update={"config": other}).model_dump_json()
    path.write_text(text, encoding="utf-8", newline="\n")
    monkeypatch.setattr(Evaluator, "run", run)
    _, result = _walk(services, request)
    assert "fast = 3, slow = 20 failed in 3 window(s): boom" in result.warnings
    assert "nautilus engine" in result.warnings[0]
    assert [w.chosen for w in result.windows] == [{"params.fast": 5, "params.slow": 20}] * 3
    assert len(_trials(services)) == 1


def test_a_lost_account_stops_trading() -> None:
    curve = walk_forward._Curve(single())
    curve.equity_cents = [-500]
    curve.add_cash([D(2023, 1, 3), D(2023, 1, 4)])
    assert curve.equity_cents == [-500, -500, -500]
