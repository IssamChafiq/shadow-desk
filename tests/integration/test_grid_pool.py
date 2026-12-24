"""The study pool: same results as inline, stops quickly, never outlives its parent."""

from __future__ import annotations

import ctypes
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from _support.grid import Sink, build_market, single, stack
from shadowdesk.services import Services
from shadowdesk.validation import evaluate
from shadowdesk.validation.evaluate import EvalTask, EvaluationStoppedError, Evaluator


@pytest.fixture
def services() -> Iterator[Services]:
    built = build_market()
    yield built
    built.close()


def test_pool_results_are_the_inline_results(
    services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    tasks = [EvalTask(i, single(params={"fast": 3 + i, "slow": 30})) for i in range(4)]
    tasks.append(EvalTask(4, stack()))
    tasks.append(EvalTask(5, single(params={"fast": 40, "slow": 30})))
    inline = Evaluator(services.runs, 0).run(tasks, Sink(), keep_equity=True)
    monkeypatch.setattr(evaluate, "POOL_THRESHOLD_S", 0.0)
    monkeypatch.delenv("POLARS_MAX_THREADS", raising=False)
    used: list[int] = []
    run_pool = Evaluator._run_pool

    def spy(self: Evaluator, *args: object) -> None:
        used.append(len(args))
        run_pool(self, *args)  # type: ignore[arg-type]

    monkeypatch.setattr(Evaluator, "_run_pool", spy)
    sink = Sink()
    pooled = Evaluator(services.runs, 2).run(tasks, sink, keep_equity=True)
    assert used and pooled == inline
    assert [r.key for r in pooled] == list(range(6))
    assert pooled[5].error is not None and sink.fractions[-1] == 1.0
    assert "POLARS_MAX_THREADS" not in os.environ


def test_the_thread_limit_is_restored(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("POLARS_MAX_THREADS", "3")
    blas = os.environ.get("OPENBLAS_NUM_THREADS")
    with evaluate._limited_children():
        assert os.environ["POLARS_MAX_THREADS"] == "1"
        assert os.environ.get("OPENBLAS_NUM_THREADS") == blas
    assert os.environ["POLARS_MAX_THREADS"] == "3"


def test_a_garch_fit_is_the_same_in_a_pool_process(
    services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On these symbols the GARCH optimiser is sensitive to the BLAS thread count."""
    config = stack(
        sleeves=[
            {"strategy": "sma_cross", "params": {"fast": 5, "slow": 20}, "symbols": ["FAKEB"]},
            {
                "strategy": "ts_momentum",
                "params": {"lookback": 60},
                "symbols": ["FAKEB", "FAKEC", "FAKED"],
            },
        ]
    )
    tasks = [EvalTask(i, config) for i in range(3)]
    inline = Evaluator(services.runs, 0).run(tasks, Sink(), keep_equity=True)
    monkeypatch.setattr(evaluate, "POOL_THRESHOLD_S", 0.0)
    pooled = Evaluator(services.runs, 2).run(tasks, Sink(), keep_equity=True)
    assert [r.equity_cents[-1] for r in pooled] == [r.equity_cents[-1] for r in inline]
    assert pooled == inline


def test_cancel_stops_the_pool_quickly(services: Services, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(evaluate, "POOL_THRESHOLD_S", 0.0)

    class CancelAfterFirstPoolResult(Sink):
        cancelled_at = 0.0

        def progress(self, fraction: float, message: str) -> None:
            super().progress(fraction, message)
            if len(self.fractions) == 2:  # one inline, then the first from the pool
                self.cancel = True
                self.cancelled_at = time.monotonic()

    sink = CancelAfterFirstPoolResult()
    tasks = [EvalTask(i, stack()) for i in range(12)]
    with pytest.raises(EvaluationStoppedError) as stopped:
        Evaluator(services.runs, 2).run(tasks, sink)
    assert time.monotonic() - sink.cancelled_at < 3.0
    completed = stopped.value.completed
    assert 2 <= len(completed) < 12 and all(r.error is None for r in completed)
    assert not [t for t in threading.enumerate() if t.name == "QueueFeederThread"]


PARENT = """
import multiprocessing, os, time

from _support.grid import Sink, build_market, stack
from shadowdesk.validation import evaluate
from shadowdesk.validation.evaluate import EvalTask, Evaluator


class Report(Sink):
    def progress(self, fraction, message):
        super().progress(fraction, message)
        if len(self.fractions) == 2:
            pids = [p.pid for p in multiprocessing.active_children()]
            print("PIDS", os.getpid(), *pids, flush=True)
            time.sleep(120)


if __name__ == "__main__":
    evaluate.POOL_THRESHOLD_S = 0.0
    services = build_market()
    Evaluator(services.runs, 2).run([EvalTask(i, stack()) for i in range(12)], Report())
"""


def _alive(pid: int) -> bool:
    if sys.platform != "win32":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        return True
    kernel = ctypes.WinDLL("kernel32")
    handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if not handle:
        return False
    try:
        return kernel.WaitForSingleObject(handle, 0) != 0  # 0: the process has ended
    finally:
        kernel.CloseHandle(handle)


def test_killing_the_parent_leaves_no_pool_process(tmp_path: Path) -> None:
    script = tmp_path / "parent.py"
    script.write_text(PARENT, encoding="utf-8", newline="\n")
    tests = str(Path(__file__).resolve().parents[1])
    log = tmp_path / "parent.log"
    with log.open("wb") as out:
        proc = subprocess.Popen(  # noqa: S603
            [sys.executable, str(script)],
            env=os.environ | {"PYTHONPATH": tests},
            stdout=out,
            stderr=subprocess.STDOUT,
        )
    pids: list[int] = []
    try:
        deadline = time.monotonic() + 90
        while not pids and time.monotonic() < deadline and proc.poll() is None:
            lines = log.read_text(encoding="utf-8", errors="replace").split("\n")[:-1]
            pids = [int(p) for x in lines if x.startswith("PIDS ") for p in x.split()[1:]]
            time.sleep(0.2)
        assert len(pids) >= 2, log.read_text(encoding="utf-8", errors="replace")
        parent, children = pids[0], pids[1:]
        assert all(_alive(p) for p in children)
        os.kill(parent, signal.SIGTERM)  # on Windows: ends it at once, with no cleanup
        deadline = time.monotonic() + 5
        while any(_alive(p) for p in children) and time.monotonic() < deadline:
            time.sleep(0.2)
        assert not [p for p in children if _alive(p)]
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(30)
        for pid in pids[1:]:
            if _alive(pid):
                os.kill(pid, signal.SIGTERM)
