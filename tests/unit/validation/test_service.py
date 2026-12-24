"""The study life cycle with a small fake service, the job lane and the wiring around it."""

from __future__ import annotations

import datetime as dt
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from _support.market import Clock, FakeProvider, make_bars, utc
from shadowdesk.core.config import RunConfig
from shadowdesk.data.schema import PriceBasis
from shadowdesk.jobs import handlers
from shadowdesk.jobs.handlers import execute_job
from shadowdesk.jobs.models import JobState, Lane, ProgressSink
from shadowdesk.jobs.worker import Worker, process_executor
from shadowdesk.paper import store as paper_store
from shadowdesk.runs.service import RunSetupError
from shadowdesk.runs.store import RunNotFoundError
from shadowdesk.services import Services, build_services
from shadowdesk.settings import VaultSettings, WorkerSettings, get_settings
from shadowdesk.validation.models import (
    ParamAxis,
    RobustnessRequest,
    RobustnessResult,
    SweepRequest,
    WalkForwardRequest,
)
from shadowdesk.validation.studies import Study, StudyKind, StudyNotFoundError
from shadowdesk.validation.sweeps import StoredPoint, StoredSweepResult, SweepService
from shadowdesk.validation.trials import TrialSource
from shadowdesk.validation.vault import VaultLockedError

D = dt.date
FIRST, LAST = D(2024, 3, 15), D(2024, 3, 28)
AXES = [ParamAxis(path="params.fast", values=[3, 4])]


class _Result(BaseModel):
    value: int


class FakeService(SweepService):
    """A sweep that computes nothing; ``during`` runs in the middle of the job."""

    result_model = _Result  # type: ignore[assignment]
    during: Any = None

    def validate(self, request: SweepRequest, config: RunConfig) -> str:
        return f"Fake study of {config.strategy}"

    def compute(  # type: ignore[override]
        self, study: Study, request: SweepRequest, config: RunConfig, ctx: ProgressSink
    ) -> _Result:
        if self.during is not None:
            self.during(study, ctx)
        return _Result(value=request.seed)


def _config() -> RunConfig:
    return RunConfig(
        strategy="sma_cross",
        params={"fast": 3, "slow": 8},
        symbols=["FAKEA"],
        start=FIRST,
        end=LAST,
        price_basis=PriceBasis.RAW_WITH_ACTIONS,
        benchmark=None,
    )


class _Sink:
    def report(self, message: str, **_: object) -> None: ...

    def progress(self, fraction: float, message: str) -> None: ...

    @property
    def cancel_requested(self) -> bool:
        return False

    def raise_if_cancelled(self) -> None: ...


@pytest.fixture
def services(monkeypatch: pytest.MonkeyPatch) -> Iterator[Services]:
    provider = FakeProvider(bars={"FAKEA": make_bars(D(2023, 6, 1), LAST, base=50)})
    clock = Clock(utc(2024, 3, 28, 22))
    built = build_services(get_settings(), providers=lambda: [provider], clock=clock)
    monkeypatch.setattr(paper_store, "_now", lambda: clock())
    built.data.ingestor().refresh_many(["FAKEA"])
    built.sweeps = FakeService(built.sweeps.deps)
    yield built
    built.close()


@pytest.fixture
def run_id(services: Services) -> str:
    return str(services.runs.run_job(_config(), _Sink())["run_id"])


def _request(run_id: str, **over: Any) -> SweepRequest:
    return SweepRequest(run_id=run_id, axes=AXES, seed=7, **over)


def _lock(services: Services, monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(start: dt.date, end: dt.date) -> None:
        raise VaultLockedError(D(2024, 3, 1), D(2025, 2, 28))

    monkeypatch.setattr(services.vault, "check", refuse)


def _run_next(services: Services) -> JobState:
    job = services.queue.claim(Lane.STUDY, "w")
    assert job is not None
    return execute_job(services, job.id, job.kind, job.payload)


def test_submit_then_job_stores_the_result(services: Services, run_id: str) -> None:
    study = services.sweeps.submit(_request(run_id))
    assert study.state is JobState.QUEUED and study.job_id is not None
    assert study.label == "Fake study of sma_cross" and study.base_run_id == run_id
    assert study.research_family == _config().research_family and not study.post_vault
    job = services.queue.get(study.job_id)
    assert job is not None and job.kind == "sweep" and job.lane is Lane.STUDY

    assert _run_next(services) is JobState.SUCCEEDED
    done = services.studies.get(study.study_id)
    assert done.state is JobState.SUCCEEDED
    assert services.studies.result(study.study_id, _Result) == _Result(value=7)
    finished = services.queue.get(study.job_id)
    assert finished is not None and finished.result is not None
    assert finished.result["study_id"] == study.study_id and finished.result["summary"]


def test_base_config_uses_the_reference_engine_and_request_dates(
    services: Services, run_id: str
) -> None:
    record = services.runs.store.load(run_id)
    other = record.model_copy(
        update={"config": record.config.model_copy(update={"engine": "nautilus"})}
    )
    path = services.runs.store.path(run_id) / "run.json"
    path.write_text(other.model_dump_json(), encoding="utf-8", newline="\n")
    _, config = services.sweeps.base_config(_request(run_id, start=D(2024, 3, 18)))
    assert config.engine == "reference"
    assert (config.start, config.end) == (D(2024, 3, 18), LAST)


@pytest.mark.parametrize(
    ("over", "field"), [({"start": D(2025, 1, 2)}, "start"), ({"end": D(2024, 1, 2)}, "end")]
)
def test_a_bad_date_range_is_a_setup_error(
    services: Services, run_id: str, over: dict[str, Any], field: str
) -> None:
    with pytest.raises(RunSetupError, match="end must be after start") as error:
        services.sweeps.submit(_request(run_id, **over))
    assert error.value.field == field
    assert services.studies.list() == []


def test_an_unknown_run_is_not_found(services: Services) -> None:
    with pytest.raises(RunNotFoundError):
        services.sweeps.submit(_request("r-20240101-000000-abcdef"))


def test_the_vault_blocks_submit_and_the_job(
    services: Services, run_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    study = services.sweeps.submit(_request(run_id))
    _lock(services, monkeypatch)
    with pytest.raises(VaultLockedError) as error:
        services.sweeps.submit(_request(run_id))
    assert error.value.field == "end" and "2024-02-29" in error.value.message
    assert len(services.studies.list()) == 1 and len(services.queue.recent()) == 1

    assert _run_next(services) is JobState.FAILED
    failed = services.studies.get(study.study_id)
    assert failed.state is JobState.FAILED and "is the vault" in (failed.error or "")
    with pytest.raises(VaultLockedError):
        services.runs.run_job(_config(), _Sink())
    assert services.runs.store.count() == 1  # only the run made before the lock


def test_a_paper_session_is_not_blocked_by_the_vault(
    services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    _lock(services, monkeypatch)
    account = services.paper.create_account(name="Paper", config=_config())
    assert services.paper_sessions.run_until(account.id)
    assert services.runs.prepare(_config()).symbols == ["FAKEA"]


@pytest.mark.parametrize("when", ["queued", "running"])
def test_a_cancelled_job_leaves_the_study_cancelled(
    services: Services, run_id: str, when: str
) -> None:
    study = services.sweeps.submit(_request(run_id))
    assert study.job_id is not None
    if when == "queued":
        services.queue.cancel(study.job_id)
    else:
        # The job body returns normally right after the request: nothing may be saved.
        services.sweeps.during = lambda s, ctx: services.queue.cancel(s.job_id)
        assert _run_next(services) is JobState.CANCELLED
    assert services.studies.get(study.study_id).state is JobState.CANCELLED
    assert services.studies.result(study.study_id, _Result) is None


@pytest.mark.parametrize("step", ["submit", "attach_job"])
def test_a_failed_submit_leaves_no_study(
    services: Services, run_id: str, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    def broken(*args: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(services.queue if step == "submit" else services.studies, step, broken)
    with pytest.raises(OSError, match="disk full"):
        services.sweeps.submit(_request(run_id))
    assert services.studies.list() == []
    assert all(j.state is JobState.CANCELLED for j in services.queue.recent())


@pytest.mark.parametrize("fails", [False, True])
def test_a_job_claimed_before_the_attach_finds_its_study(
    services: Services, run_id: str, fails: bool
) -> None:
    study = services.studies.create(
        StudyKind.SWEEP,
        family="f",
        base_run_id=run_id,
        label="early",
        request=_request(run_id),
        post_vault=False,
        now=utc(2024, 3, 28, 22),
    )
    job = services.queue.submit("sweep", "early", {"study_id": study.study_id}, Lane.STUDY)
    if fails:

        def explode(s: Study, ctx: ProgressSink) -> None:
            raise RuntimeError("no data")

        services.sweeps.during = explode
    _run_next(services)
    after = services.studies.get(study.study_id)
    assert after.job_id == job.id
    assert after.state is (JobState.FAILED if fails else JobState.SUCCEEDED)


def test_one_study_at_a_time_while_backtests_still_run(
    services: Services, run_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate = threading.Event()

    def wait(*_: object) -> dict[str, Any]:
        assert gate.wait(20)
        return {}

    monkeypatch.setitem(handlers.HANDLERS, "wait", wait)
    services.sweeps.during = lambda s, ctx: gate.wait(20)
    first = services.sweeps.submit(_request(run_id))
    second = services.sweeps.submit(_request(run_id))
    backtest = services.queue.submit("wait", "backtest", {}, Lane.COMPUTE)
    settings = WorkerSettings(processes=1, poll_interval_s=0.01)
    pool = ThreadPoolExecutor(max_workers=settings.processes + 2)
    worker = Worker(
        services.queue, settings=settings, execute=partial(execute_job, services), executor=pool
    )
    try:
        assert worker.tick() == 2
        assert services.studies.get(first.study_id).state is JobState.RUNNING
        assert services.studies.get(second.study_id).state is JobState.QUEUED
        assert services.queue.state(backtest.id) is JobState.RUNNING
        gate.set()
        deadline = time.monotonic() + 20
        while services.studies.get(second.study_id).state is not JobState.SUCCEEDED:
            assert time.monotonic() < deadline
            worker.tick()
            time.sleep(0.02)
    finally:
        gate.set()
        pool.shutdown(wait=True)


def test_every_study_kind_has_a_handler_on_the_study_lane() -> None:
    for kind in ("sweep", "walk_forward", "robustness"):
        assert handlers.LANES[kind] is Lane.STUDY and kind in handlers.HANDLERS
    executor = process_executor(WorkerSettings(processes=3))
    try:
        assert executor._max_workers == 5  # three backtests, one data job, one study
    finally:
        executor.shutdown()


def _study(services: Services, kind: StudyKind, run_id: str, request: BaseModel) -> Study:
    return services.studies.create(
        kind,
        family=_config().research_family,
        base_run_id=run_id,
        label="x",
        request=request,
        post_vault=True,
        now=utc(2024, 3, 28, 22),
    )


def test_detail_without_a_result_still_counts_the_trials(services: Services, run_id: str) -> None:
    services.sweeps = SweepService(services.sweeps.deps)
    requests: list[tuple[Any, StudyKind, BaseModel]] = [
        (services.sweeps, StudyKind.SWEEP, _request(run_id)),
        (
            services.walk_forward,
            StudyKind.WALK_FORWARD,
            WalkForwardRequest(run_id=run_id, axes=AXES),
        ),
        (services.robustness, StudyKind.ROBUSTNESS, RobustnessRequest(run_id=run_id)),
    ]
    ids = {}
    for service, kind, request in requests:
        study = _study(services, kind, run_id, request)
        ids[kind] = study.study_id
        out = service.detail(study.study_id)
        assert out.result is None and out.study.state is JobState.QUEUED
        assert out.request == request
        assert out.trials.trial_count == 1 and out.trials.post_vault
        # Robustness judges the base run; the other two have no result to deflate yet.
        psr = services.runs.store.load(run_id).metrics.psr
        assert out.trials.dsr == (
            pytest.approx(psr, abs=1e-9) if kind is StudyKind.ROBUSTNESS else None
        )
    for service, kind, _ in requests:
        for other, study_id in ids.items():
            if other is not kind:
                with pytest.raises(StudyNotFoundError):
                    service.detail(study_id)


def test_detail_with_a_result(services: Services, run_id: str) -> None:
    sweeps = SweepService(services.sweeps.deps)
    study = _study(services, StudyKind.SWEEP, run_id, _request(run_id))
    point = StoredPoint(
        index=0,
        values={"params.fast": 3},
        config_hash="h",
        sharpe=1.2,
        cagr=0.1,
        calmar=None,
        max_drawdown=-0.1,
        volatility=0.2,
        turnover=1.0,
        psr=0.8,
        trades=4,
        error=None,
        sessions=250,
        skewness=-0.1,
        kurtosis=1.0,
    )
    stored = StoredSweepResult(axes=AXES, points=[point], warnings=["w"])
    services.studies.finish(study.study_id, stored, utc(2024, 3, 28, 23))
    out = sweeps.detail(study.study_id)
    assert out.result is not None and out.result.warnings == ["w"]
    assert out.result.points[0].sharpe == 1.2
    assert "skewness" not in out.model_dump()["result"]["points"][0]

    robust = _study(services, StudyKind.ROBUSTNESS, run_id, RobustnessRequest(run_id=run_id))
    result = RobustnessResult(
        bootstrap=None, costs=[], starts=[], common_start=None, warnings=["flat"]
    )
    services.studies.finish(robust.study_id, result, utc(2024, 3, 28, 23))
    assert services.robustness.detail(robust.study_id).result == result


def test_runs_are_tagged_post_vault_and_contexts_use_one_registry_query(
    services: Services, run_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(services.vault, "post_vault", lambda: True)
    later = str(services.runs.run_job(_config(), _Sink())["run_id"])
    assert services.sweeps.submit(_request(later)).post_vault
    records = [services.runs.store.load(run_id), services.runs.store.load(later)]
    services.trials.record_many(
        _config().research_family,
        TrialSource.SWEEP,
        "s",
        [("a", 0.5)],
        post_vault=False,
        now=utc(2024, 3, 28, 23),
    )
    queries: list[object] = []
    stats = services.trials.stats

    def counted(families: Any) -> Any:
        queries.append(families)
        return stats(families)

    monkeypatch.setattr(services.trials, "stats", counted)
    contexts = services.contexts.for_runs(records)
    assert len(queries) == 1
    assert [contexts[r.run_id].post_vault for r in records] == [False, True]
    assert all(c.trial_count == 3 for c in contexts.values())


@pytest.mark.parametrize(
    "values", [[], list(range(51)), [1, 1], [2, 2.0], ["a", "a"], [float("nan")]]
)
def test_invalid_axis_values_are_refused(values: list[Any]) -> None:
    with pytest.raises(ValidationError):
        ParamAxis(path="params.fast", values=values)


def test_axis_values_keep_their_types_and_each_path_has_one_axis() -> None:
    axis = ParamAxis(path="p", values=[True, 1, "1", 1.5])
    assert [type(v) for v in axis.values] == [bool, int, str, float]
    with pytest.raises(ValidationError, match="one axis"):
        SweepRequest(run_id="r", axes=[axis, axis])
    four = [ParamAxis(path=str(i), values=[1]) for i in range(4)]
    assert SweepRequest(run_id="r", axes=four).max_points == 100
    with pytest.raises(ValidationError):
        WalkForwardRequest(run_id="r", axes=four)


def test_the_vault_period_is_a_writable_setting(services: Services) -> None:
    period = VaultSettings(start=D(2025, 1, 1), end=D(2025, 12, 31))
    services.settings.update({"vault": period})
    assert services.settings.effective().vault == period
    assert services.settings.sources()["vault.start"] == "override"


def test_with_one_trial_the_dsr_is_the_stored_psr_of_a_real_run(
    services: Services, run_id: str
) -> None:
    record = services.runs.store.load(run_id)
    context = services.contexts.for_runs([record])[run_id]
    assert context.trial_count == 1 and context.expected_max_sharpe == 0.0
    assert record.metrics.psr is not None
    assert context.dsr == pytest.approx(record.metrics.psr, abs=1e-9)
