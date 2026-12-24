"""The reference engine: a small, readable event loop over sessions.

The loop itself is :meth:`~shadowdesk.engines.reference.stepper.Stepper.advance`:
a backtest is that one-session step repeated over the run window, with the
per-session rows collected into a :class:`~shadowdesk.engines.base.RunResult`.
Paper accounts run the very same step, one session at a time, from a stored
snapshot. See the stepper's docstring for the order of events inside a
session, and for the price bases.
"""

from __future__ import annotations

from shadowdesk.engines.base import EngineRequest, RunResult, RunStoppedError
from shadowdesk.engines.collect import RunCollector
from shadowdesk.engines.reference.stepper import Stepper

ENGINE_NAME = "reference"


class ReferenceEngine:
    name = ENGINE_NAME

    def run(self, request: EngineRequest) -> RunResult:
        return _Run(request).execute()


class _Run:
    def __init__(self, request: EngineRequest) -> None:
        self.req = request
        self.stepper = Stepper(request)

    def execute(self) -> RunResult:
        req = self.req
        stepper = self.stepper
        collector = RunCollector()
        stepper.begin()
        total = stepper.end - req.start_index + 1
        every = max(1, total // 50)
        for k, i in enumerate(range(req.start_index, stepper.end + 1)):
            if req.should_stop is not None and req.should_stop():
                raise RunStoppedError
            record = stepper.advance(i)
            collector.add(record)
            if req.on_progress is not None and (k % every == 0 or i == stepper.end):
                req.on_progress((k + 1) / total, str(record.session))
        return collector.result(ENGINE_NAME, stepper)
