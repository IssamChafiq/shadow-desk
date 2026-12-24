"""The evaluator must give the numbers of normal runs, without storing runs."""

from __future__ import annotations

import datetime as dt
import subprocess
import sys
from collections.abc import Iterator

import polars as pl
import pytest

from _support.grid import LAST, SYMBOLS, Sink, build_market, single, stack
from shadowdesk.core.config import RunConfig
from shadowdesk.services import Services
from shadowdesk.validation import grid_worker
from shadowdesk.validation.evaluate import (
    EvalResult,
    EvalTask,
    EvaluationStoppedError,
    Evaluator,
)

D = dt.date


@pytest.fixture
def services() -> Iterator[Services]:
    built = build_market()
    yield built
    built.close()


def _assert_same_as_runs(services: Services, configs: list[RunConfig]) -> list[EvalResult]:
    tasks = [EvalTask(i, c) for i, c in enumerate(configs)]
    results = Evaluator(services.runs, 0).run(tasks, Sink(), keep_equity=True)
    assert [r.key for r in results] == list(range(len(configs)))
    for config, result in zip(configs, results, strict=True):
        record = services.runs.execute(services.runs.prepare(config))
        equity = pl.read_parquet(services.runs.store.path(record.run_id) / "equity.parquet")
        assert result.error is None
        assert result.config_hash == record.config_hash
        assert result.sessions == equity["session"].to_list()
        assert result.equity_cents == [round(v * 100) for v in equity["equity"].to_list()]
        assert result.metrics == record.metrics
        assert record.metrics.trades > 0
    return results


@pytest.mark.parametrize(
    "config",
    [
        single(),
        single(
            strategy="xs_momentum",
            params={"lookback": 60, "skip": 5, "top_fraction": 0.5},
            symbols=SYMBOLS,
        ),
        single(price_basis="raw_with_actions"),
        stack(),
    ],
    ids=["single", "ranking", "raw", "stack"],
)
def test_a_task_equals_a_normal_run(services: Services, config: RunConfig) -> None:
    _assert_same_as_runs(services, [config])


def test_windows_and_warmups_share_one_panel(
    services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The GARCH overlay reads all the history it sees: each task must see only its own."""
    garch = {"estimator": "garch", "garch_min_obs": 252}
    configs = [
        stack(overlays=[{"id": "vol_target", "params": garch | {"vol_lookback": n}}])
        for n in (260, 700)
    ]
    configs.append(stack(start=D(2022, 1, 3), end=D(2023, 1, 31)))
    loads: list[tuple[object, ...]] = []
    load = services.runs.load_panel

    def counting(*args: object) -> object:
        loads.append(args)
        return load(*args)  # type: ignore[arg-type]

    monkeypatch.setattr(services.runs, "load_panel", counting)
    tasks = [EvalTask(i, c) for i, c in enumerate(configs)]
    Evaluator(services.runs, 0).run(tasks, Sink())
    assert len(loads) == 1
    results = _assert_same_as_runs(services, configs)
    # the warm-up really matters here, so sharing untrimmed history would be noticed
    assert results[0].equity_cents != results[1].equity_cents


def test_a_refused_task_does_not_stop_the_others(services: Services) -> None:
    sink = Sink()
    evaluator = Evaluator(services.runs, 0)
    bad = single(params={"fast": 30, "slow": 20})
    unknown = single(symbols=["FAKEA", "FAKEZZ"])
    results = evaluator.run([EvalTask(7, bad), EvalTask(8, unknown), EvalTask(9, single())], sink)
    assert [r.key for r in results] == [7, 8, 9]
    assert results[0].metrics is None and "shorter" in (results[0].error or "")
    assert results[0].config_hash == bad.config_hash()
    assert results[1].error is None and results[2].error is None
    assert results[2].sessions == [] and results[2].equity_cents == []
    # the data warning is logged once; engine warnings are kept without a log line
    assert evaluator.warnings.count("FAKEZZ excluded: no stored data") == 1
    assert sink.messages == ["FAKEZZ excluded: no stored data"]
    assert sink.fractions[-1] == 1.0


def test_a_failing_simulation_is_that_task_s_error(
    services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = []
    trim = grid_worker.PanelCache.get

    def once(cache: grid_worker.PanelCache, group: int, warmup_start: dt.date) -> object:
        calls.append(group)
        if len(calls) == 1:
            raise ZeroDivisionError("boom")
        return trim(cache, group, warmup_start)

    monkeypatch.setattr(grid_worker.PanelCache, "get", once)
    results = Evaluator(services.runs, 0).run(
        [EvalTask(0, single()), EvalTask(1, single())], Sink()
    )
    assert results[0].error == "ZeroDivisionError: boom" and results[1].error is None


def test_a_capital_override_keeps_the_hash(services: Services) -> None:
    config = single()
    results = Evaluator(services.runs, 0).run(
        [EvalTask(0, config, initial_capital_cents=5_000_000), EvalTask(1, config)],
        Sink(),
        keep_equity=True,
    )
    assert results[0].config_hash == results[1].config_hash
    own = _assert_same_as_runs(services, [single(initial_capital=50_000.0)])[0]
    assert results[0].equity_cents == own.equity_cents
    assert results[0].metrics == own.metrics


def test_another_engine_is_a_programming_error(services: Services) -> None:
    with pytest.raises(ValueError, match="reference engine"):
        Evaluator(services.runs, 0).run([EvalTask(0, single(engine="nautilus"))], Sink())


def test_cancel_hands_over_the_finished_results(services: Services) -> None:
    class Cancelling(Sink):
        def progress(self, fraction: float, message: str) -> None:
            self.cancel = True

    tasks = [EvalTask(i, single(end=LAST)) for i in range(3)]
    with pytest.raises(EvaluationStoppedError) as stopped:
        Evaluator(services.runs, 0).run(tasks, Cancelling())
    assert [r.key for r in stopped.value.completed] == [0]


def test_the_pool_module_stays_light() -> None:
    code = (
        "import sys, shadowdesk.validation.grid_worker\n"
        "heavy = ['shadowdesk.jobs.handlers', 'shadowdesk.runs.service',"
        " 'shadowdesk.services', 'shadowdesk.data.service']\n"
        "print([m for m in heavy if m in sys.modules])"
    )
    out = subprocess.run(  # noqa: S603
        [sys.executable, "-c", code], capture_output=True, text=True, check=True, timeout=60
    )
    assert out.stdout.strip() == "[]"
