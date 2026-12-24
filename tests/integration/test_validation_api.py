"""The validation endpoints and the trial context on runs.

The study computations and the vault rules are replaced where a test needs an
answer from them; no job is run.
"""

from __future__ import annotations

import datetime as dt
import math
from collections.abc import Sequence
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient
from httpx2 import Response

from _support.api import API, VAULT_END, VAULT_START
from _support.market import Clock, FakeProvider, make_bars, utc
from shadowdesk.api.main import create_app
from shadowdesk.core.config import RunConfig
from shadowdesk.data.schema import PriceBasis
from shadowdesk.jobs.models import JobState, Lane
from shadowdesk.runs.models import RunRecord
from shadowdesk.runs.service import RunSetupError
from shadowdesk.services import Services
from shadowdesk.validation.models import (
    RobustnessRequest,
    SweepRequest,
    TrialContext,
    VaultOut,
    WalkForwardRequest,
)
from shadowdesk.validation.studies import Study, StudyKind
from shadowdesk.validation.trials import TrialSource
from shadowdesk.validation.vault import VaultLockedError

D = dt.date
FIRST, LAST = D(2024, 3, 15), D(2024, 3, 28)
NOW = utc(2024, 3, 28, 22)
UNKNOWN_RUN = "r-20240101-000000-abcdef"
UNKNOWN_STUDY = "s-20240101-000000-abcdef"
AXES = [{"path": "params.fast", "values": [3, 4]}]
REASON = "final test of the chosen strategy"

#: POST path, GET path, service attribute, kind and a request model of each study.
STUDIES = [
    ("sweeps", "sweeps", "sweeps", StudyKind.SWEEP, SweepRequest, {"axes": AXES}),
    (
        "walkforward",
        "walkforward",
        "walk_forward",
        StudyKind.WALK_FORWARD,
        WalkForwardRequest,
        {"axes": AXES},
    ),
    (
        "validation/bootstrap",
        "validation",
        "robustness",
        StudyKind.ROBUSTNESS,
        RobustnessRequest,
        {},
    ),
]


class _Sink:
    def report(self, message: str, **_: object) -> None: ...

    def progress(self, fraction: float, message: str) -> None: ...

    @property
    def cancel_requested(self) -> bool:
        return False

    def raise_if_cancelled(self) -> None: ...


@pytest.fixture
def client() -> TestClient:
    """The API without a running worker: queued jobs stay queued."""
    provider = FakeProvider(bars={"FAKEA": make_bars(D(2023, 6, 1), LAST, base=50)})
    app = create_app(
        web_dist=None, providers=lambda: [provider], clock=Clock(NOW), worker="external"
    )
    app.state.services.data.ingestor().refresh_many(["FAKEA"])
    return TestClient(app)


@pytest.fixture
def services(client: TestClient) -> Services:
    built: Services = client.app.state.services  # type: ignore[attr-defined]
    return built


def _config(**over: Any) -> RunConfig:
    values: dict[str, Any] = {
        "strategy": "sma_cross",
        "params": {"fast": 3, "slow": 8},
        "symbols": ["FAKEA"],
        "start": FIRST,
        "end": LAST,
        "price_basis": PriceBasis.RAW_WITH_ACTIONS,
        "benchmark": None,
    }
    return RunConfig(**values | over)


def _run(services: Services, **over: Any) -> RunRecord:
    run_id = str(services.runs.run_job(_config(**over), _Sink())["run_id"])
    return services.runs.store.load(run_id)


@pytest.fixture
def record(services: Services) -> RunRecord:
    return _run(services)


def _run_body(**over: Any) -> dict[str, Any]:
    return {
        "strategy": "sma_cross",
        "params": {"fast": 3, "slow": 8},
        "symbols": ["FAKEA"],
        "start": str(FIRST),
        "end": str(LAST),
        "price_basis": "raw_with_actions",
        "benchmark": None,
    } | over


def _refuse(*_: object) -> None:
    raise VaultLockedError(D(2024, 3, 1), D(2025, 2, 28))


def _loc(response: Response) -> list[list[str | int]]:
    assert response.status_code == 422, response.text
    assert response.headers["content-type"].startswith("application/problem+json")
    return [error["loc"] for error in response.json()["errors"]]


def _study(
    services: Services, kind: StudyKind, run_id: str, *, minute: int = 0, **request: Any
) -> Study:
    model = next(s[4] for s in STUDIES if s[3] is kind)
    return services.studies.create(
        kind,
        family="f",
        base_run_id=run_id,
        label="stored",
        request=model(run_id=run_id, **request),
        post_vault=False,
        now=NOW + dt.timedelta(minutes=minute),
    )


@pytest.mark.parametrize(("post", "get", "name", "kind", "model", "body"), STUDIES)
def test_create_a_study_then_read_it(
    client: TestClient,
    services: Services,
    record: RunRecord,
    monkeypatch: pytest.MonkeyPatch,
    post: str,
    get: str,
    name: str,
    kind: StudyKind,
    model: type,
    body: dict[str, Any],
) -> None:
    monkeypatch.setattr(getattr(services, name), "validate", lambda request, config: "Fake")
    created = client.post(f"{API}/{post}", json={"run_id": record.run_id, **body})
    assert created.status_code == 202, created.text
    accepted = created.json()
    assert accepted["state"] == JobState.QUEUED
    job = services.queue.claim(Lane.STUDY, "test")
    assert job is not None and job.id == accepted["job_id"]
    assert job.payload == {"study_id": accepted["study_id"]}

    got = client.get(f"{API}/{get}/{accepted['study_id']}")
    assert got.status_code == 200, got.text
    out = got.json()
    assert out["study"]["kind"] == kind and out["study"]["base_run_id"] == record.run_id
    assert out["request"]["run_id"] == record.run_id and out["result"] is None
    assert out["trials"]["trial_count"] == 1


@pytest.mark.parametrize(("post", "get", "name", "kind", "model", "body"), STUDIES)
def test_study_errors(
    client: TestClient,
    services: Services,
    record: RunRecord,
    monkeypatch: pytest.MonkeyPatch,
    post: str,
    get: str,
    name: str,
    kind: StudyKind,
    model: type,
    body: dict[str, Any],
) -> None:
    service = getattr(services, name)
    unknown = client.post(f"{API}/{post}", json={"run_id": UNKNOWN_RUN, **body})
    assert unknown.status_code == 404 and unknown.json()["detail"] == f"unknown run {UNKNOWN_RUN}"
    other = next(s[3] for s in STUDIES if s[3] is not kind)
    wrong = _study(
        services, other, record.run_id, **({} if other is StudyKind.ROBUSTNESS else {"axes": AXES})
    )
    for study_id in (UNKNOWN_STUDY, wrong.study_id, "nonsense"):
        missing = client.get(f"{API}/{get}/{study_id}")
        assert missing.status_code == 404
        assert missing.json()["detail"] == f"unknown study {study_id}"

    extra = client.post(f"{API}/{post}", json={"run_id": record.run_id, "nope": 1, **body})
    assert ["body", "nope"] in _loc(extra)

    def impossible(request: object, config: object) -> str:
        raise RunSetupError("axes", "no such parameter")

    monkeypatch.setattr(service, "validate", impossible)
    valid = {"run_id": record.run_id, **body}
    assert _loc(client.post(f"{API}/{post}", json=valid)) == [["body", "axes"]]

    monkeypatch.setattr(service, "validate", lambda request, config: "Fake")
    monkeypatch.setattr(services.vault, "check", _refuse)
    assert _loc(client.post(f"{API}/{post}", json=valid)) == [["body", "end"]]
    assert services.queue.recent() == [] and len(services.studies.list()) == 1


def test_list_studies_filters_and_orders(client: TestClient, services: Services) -> None:
    other = "r-20240202-000000-abcdef"
    sweep = _study(services, StudyKind.SWEEP, UNKNOWN_RUN, axes=AXES).study_id
    walk = _study(services, StudyKind.WALK_FORWARD, other, minute=1, axes=AXES).study_id
    robust = _study(services, StudyKind.ROBUSTNESS, UNKNOWN_RUN, minute=2).study_id

    def ids(**params: str | int) -> list[str]:
        response = client.get(f"{API}/validation/studies", params=params)
        assert response.status_code == 200, response.text
        return [s["study_id"] for s in response.json()]

    assert ids() == [robust, walk, sweep]
    assert ids(kind="walk_forward") == [walk]
    assert ids(run_id=UNKNOWN_RUN) == [robust, sweep]
    assert ids(run_id=UNKNOWN_RUN, kind="sweep") == [sweep]
    assert ids(limit=2) == [robust, walk]
    for params in ({"kind": "nope"}, {"limit": 0}, {"limit": 201}):
        assert client.get(f"{API}/validation/studies", params=params).status_code == 422


def test_get_the_vault(client: TestClient, services: Services) -> None:
    response = client.get(f"{API}/vault")
    assert response.status_code == 200
    assert VaultOut.model_validate(response.json()) == services.vault.state()


def test_unlock_the_vault(
    client: TestClient, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    reasons: list[str] = []
    opened = services.vault.state().model_copy(update={"locked": False})

    def unlock(reason: str) -> VaultOut:
        reasons.append(reason)
        return opened

    monkeypatch.setattr(services.vault, "unlock", unlock)
    response = client.post(f"{API}/vault/unlock", json={"reason": f"  {REASON}  "})
    assert response.status_code == 200 and response.json()["locked"] is False
    assert reasons == [REASON]
    for body in (
        {"reason": "too short"},
        {"reason": "   short     "},
        {"reason": "x" * 501},
        {"reason": REASON, "extra": 1},
        {},
    ):
        assert client.post(f"{API}/vault/unlock", json=body).status_code == 422
    assert reasons == [REASON]

    def already(reason: str) -> VaultOut:
        raise RunSetupError("reason", "the vault is not locked")

    monkeypatch.setattr(services.vault, "unlock", already)
    refused = client.post(f"{API}/vault/unlock", json={"reason": REASON})
    assert _loc(refused) == [["body", "reason"]]


def test_the_vault_blocks_a_run_before_it_is_queued(
    client: TestClient, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    checked: list[tuple[dt.date, dt.date]] = []
    monkeypatch.setattr(services.vault, "check", lambda start, end: checked.append((start, end)))
    assert client.post(f"{API}/runs", json=_run_body()).status_code == 202
    assert checked == [(FIRST, LAST)] and len(services.queue.recent()) == 1

    monkeypatch.setattr(services.vault, "check", _refuse)
    response = client.post(f"{API}/runs", json=_run_body())
    assert _loc(response) == [["body", "end"]]
    assert "is the vault" in response.json()["errors"][0]["msg"]
    assert len(services.queue.recent()) == 1


def test_runs_carry_their_trial_context(
    client: TestClient, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    first, second = _run(services), _run(services, params={"fast": 4, "slow": 9})
    family = first.assumptions.research_family
    for_runs = services.contexts.for_runs
    calls: list[int] = []

    def spy(records: Sequence[RunRecord]) -> dict[str, TrialContext]:
        calls.append(len(records))
        return for_runs(records)

    monkeypatch.setattr(services.contexts, "for_runs", spy)
    listed = {r["run_id"]: r for r in client.get(f"{API}/runs").json()["items"]}
    assert calls == [2]
    assert listed[first.run_id]["trial_count"] == 1
    for item in listed.values():
        assert item["trials"]["family"] == family and item["trials"]["trial_count"] == 2
        assert item["trials"]["post_vault"] is False

    detail = client.get(f"{API}/runs/{first.run_id}").json()
    assert detail["trials"]["trial_count"] == 2 and calls == [2, 1]

    ids = [first.run_id, second.run_id]
    compared = client.post(f"{API}/runs/compare", json={"run_ids": ids}).json()
    assert [r["trials"]["trial_count"] for r in compared["runs"]] == [2, 2]
    assert calls == [2, 1, 2]


def _record_trials(services: Services, family: str, sharpes: list[float | None]) -> None:
    services.trials.record_many(
        family,
        TrialSource.SWEEP,
        UNKNOWN_STUDY,
        [(f"hash-{i}", s) for i, s in enumerate(sharpes)],
        post_vault=False,
        now=NOW,
    )


def test_trials_give_the_dispersion_and_the_luck_benchmark(
    client: TestClient,
    services: Services,
    record: RunRecord,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    family = record.assumptions.research_family
    _record_trials(services, family, [0.5, 1.5, None])
    context = services.contexts.for_runs([record])[record.run_id]
    fake = context.model_copy(update={"expected_max_sharpe": 1.25})
    monkeypatch.setattr(
        services.contexts, "for_runs", lambda records: {r.run_id: fake for r in records}
    )
    body = client.get(f"{API}/trials/{family}").json()
    assert body["trial_count"] == 4 and body["next_trial"] == 5
    known = [s for s in (record.metrics.sharpe, 0.5, 1.5) if s is not None]
    assert math.isclose(body["sharpe_std"], float(np.std(known, ddof=1)))
    assert body["expected_max_sharpe"] == 1.25


@pytest.mark.parametrize(
    ("sharpes", "std"), [([], None), ([0.5, None], None), ([0.5, 1.5], math.sqrt(0.5))]
)
def test_trials_of_a_family_without_a_stored_run(
    client: TestClient, services: Services, sharpes: list[float | None], std: float | None
) -> None:
    """Below two Sharpes there is no dispersion; the luck benchmark needs a stored run."""
    _record_trials(services, "f", sharpes)
    body = client.get(f"{API}/trials/f").json()
    assert body["trial_count"] == len(sharpes) and body["expected_max_sharpe"] is None
    assert body["sharpe_std"] == (None if std is None else pytest.approx(std))


def test_settings_read_and_write_the_vault(client: TestClient) -> None:
    before = client.get(f"{API}/settings").json()
    assert before["vault"] == {"start": VAULT_START, "end": VAULT_END}
    assert before["sources"]["vault.start"] == "file"

    # A locked vault can only grow, so the new period contains the shared test one.
    period = {"start": "1989-01-02", "end": "2023-12-29"}
    put = client.put(f"{API}/settings", json={"vault": period})
    assert put.status_code == 200, put.text
    after = client.get(f"{API}/settings").json()
    assert after["vault"] == period and after["sources"]["vault.end"] == "override"

    half = client.put(f"{API}/settings", json={"vault": {"start": "2023-01-02"}})
    assert half.status_code == 422


def test_a_refused_vault_period_stores_nothing(
    client: TestClient, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(new: object) -> None:
        raise RunSetupError("vault", "a locked vault cannot be reduced")

    monkeypatch.setattr(services.vault, "check_update", refuse)
    body = {
        "schedule": {"us_session_run_time": "22:45"},
        "vault": {"start": "2023-01-02", "end": "2023-12-29"},
    }
    assert _loc(client.put(f"{API}/settings", json=body)) == [["body", "vault"]]
    stored = client.get(f"{API}/settings").json()
    assert stored["schedule"]["us_session_run_time"] == "23:15"
    assert stored["vault"] == {"start": VAULT_START, "end": VAULT_END}

    # Without the vault section the check is not asked.
    del body["vault"]
    assert client.put(f"{API}/settings", json=body).status_code == 200
