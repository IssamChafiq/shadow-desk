"""Serve Shadow Desk on synthetic data for the Playwright smoke test (``just e2e``).

1. Creates a throwaway var directory in the system temp folder.
2. Seeds it with synthetic ``FAKE*`` bars and a ``fake_e2e`` universe, through
   the real ingest path (quality checks included) with an offline provider.
3. Stores one FAKE backtest, which the paper spec promotes to a paper account.
4. Runs the real API (serving the built UI) and the real job worker on port
   8765 against that directory, until stopped, then deletes it.

The API, the worker and its job processes run on a test clock: the instant
written in the file named by ``SHADOWDESK_E2E_CLOCK_FILE``, plus the real time
since it was written. The data are historical, so the wall clock would leave no
session to run; a spec moves to a later day by rewriting the file. Both are
installed by this file only (:func:`_install_test_doubles`).

The project's ``var/`` is never touched: synthetic data cannot reach the
production store.
"""

from __future__ import annotations

import datetime as dt
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))

PORT = 8765
SYMBOLS = {
    "FAKEA": (100.0, 0.0004, 70.0),
    "FAKEB": (40.0, 0.0002, 45.0),
    "FAKEC": (60.0, 0.0001, 90.0),
}
"""symbol -> (base price, daily drift, cycle length in sessions)."""
DATA_START, DATA_END = dt.date(2010, 1, 4), dt.date(2024, 3, 28)

CLOCK_ENV = "SHADOWDESK_E2E_CLOCK_FILE"
CLOCK_START = "2024-03-27T21:30:00+00:00"
"""After the New York close and before the 23:15 Paris run time."""


class _Sink:
    """Prints ingest progress; nothing cancels the seed."""

    cancel_requested = False

    def report(self, message: str, *, progress: float | None = None, level: object = None) -> None:
        print(f"seed: {message}", flush=True)

    def progress(self, fraction: float, message: str) -> None:
        self.report(message, progress=fraction)

    def raise_if_cancelled(self) -> None:
        return None


def _bars(base: float, drift: float, cycle: float, start: dt.date, end: dt.date):  # type: ignore[no-untyped-def]
    """Trend plus a slow wave, so moving averages cross and strategies trade."""
    import polars as pl

    from shadowdesk.data.calendars import sessions_in_range
    from shadowdesk.data.schema import PROVIDER_BAR_SCHEMA, conform

    days = sessions_in_range("XNYS", start, end)
    closes = [
        round(base * (1 + drift) ** i * (1 + 0.12 * math.sin(i / cycle)), 6)
        for i in range(len(days))
    ]
    opens = [closes[0], *closes[:-1]]
    return conform(
        pl.DataFrame(
            {
                "session_date": days,
                "open": opens,
                "high": [max(o, c) * 1.005 for o, c in zip(opens, closes, strict=True)],
                "low": [min(o, c) * 0.995 for o, c in zip(opens, closes, strict=True)],
                "close": closes,
                "volume": [1_000_000] * len(days),
            }
        ),
        PROVIDER_BAR_SCHEMA,
    )


def _provider():  # type: ignore[no-untyped-def]
    """The offline source of the synthetic bars."""
    from _support.market import FakeProvider

    return FakeProvider(
        bars={s: _bars(b, d, c, DATA_START, DATA_END) for s, (b, d, c) in SYMBOLS.items()}
    )


def _now() -> dt.datetime:
    """The test clock: the instant in the clock file, plus the time since it was written."""
    path = Path(os.environ[CLOCK_ENV])
    written = dt.datetime.fromisoformat(path.read_text(encoding="utf-8").strip())
    return written + dt.timedelta(seconds=max(0.0, time.time() - path.stat().st_mtime))


def _install_test_doubles() -> None:
    """Run this process on the test clock and the offline provider.

    Test-only: the queue, worker, handlers, scheduler and API stay the real ones.
    Job timestamps and heartbeats keep the wall clock.
    """
    from shadowdesk import services
    from shadowdesk.paper import store
    from shadowdesk.paper.scheduler import Scheduler

    tick = Scheduler.tick
    services.utc_now = _now
    services.build_providers = lambda _settings: [_provider()]
    store._now = _now  # account and journal timestamps decide what counts as backfilled
    Scheduler.tick = lambda self, _wall: tick(self, _now())  # type: ignore[method-assign]


def seed(var_dir: Path) -> None:
    os.environ["SHADOWDESK_PATHS__VAR_DIR"] = str(var_dir)
    from _support.market import utc
    from shadowdesk.core.config import RunConfig
    from shadowdesk.core.execution import ExecutionConfig
    from shadowdesk.data.universes import UniverseKind, UniverseSpec
    from shadowdesk.services import build_services
    from shadowdesk.settings import get_settings

    settings = get_settings()
    real_var = (ROOT / "var").resolve()
    if settings.paths.var_dir.resolve() == real_var:
        raise SystemExit("refusing to seed synthetic data into the project's var/ directory")
    provider = _provider()
    services = build_services(
        settings, providers=lambda: [provider], clock=lambda: utc(2024, 3, 29, 22)
    )
    try:
        services.data.refresh(list(SYMBOLS), full=False, ctx=_Sink())
        services.data.universes.create_version(
            UniverseSpec(
                name="fake_e2e",
                kind=UniverseKind.ETF,
                description="Synthetic symbols for the end-to-end smoke test",
                symbols=list(SYMBOLS),
            ),
            DATA_END,
        )
        config = RunConfig(
            strategy="sma_cross",
            params={"fast": 20, "slow": 100},
            universe="fake_e2e",
            start=dt.date(2020, 1, 2),
            end=DATA_END,
            benchmark="FAKEB",
            execution=ExecutionConfig.from_costs(settings.costs),
        )
        services.runs.run_job(config, _Sink())
    finally:
        services.close()


def _remove_stale(prefix: str) -> None:
    """Delete directories left by earlier runs.

    Playwright stops this server by killing its process tree, so the cleanup
    in ``main`` does not run then. Only one server runs at a time (fixed port).
    """
    for stale in Path(tempfile.gettempdir()).glob(f"{prefix}*"):
        if stale.is_dir():
            shutil.rmtree(stale, ignore_errors=True)


def _run_cli(command: str) -> None:
    """One of the two server processes: the ordinary CLI command, under the test doubles."""
    _install_test_doubles()
    from shadowdesk.cli import app

    app([command])


def main() -> int:
    if len(sys.argv) > 1:
        _run_cli(sys.argv[1])
        return 0
    prefix = "shadowdesk-e2e-"
    _remove_stale(prefix)
    var_dir = Path(tempfile.mkdtemp(prefix=prefix))
    children: list[subprocess.Popen[bytes]] = []
    try:
        Path(os.environ[CLOCK_ENV]).write_text(CLOCK_START, encoding="utf-8")
        from _support.api import VAULT_ENV

        # Before the settings are first read; the child processes inherit it.
        os.environ.update(VAULT_ENV)
        seed(var_dir)
        env = {
            **os.environ,
            "SHADOWDESK_PATHS__VAR_DIR": str(var_dir),
            "SHADOWDESK_API__PORT": str(PORT),
        }
        for command in ("api", "worker"):
            children.append(
                # Fixed argv: this interpreter running our own CLI.
                subprocess.Popen([sys.executable, __file__, command], env=env, cwd=ROOT)  # noqa: S603
            )
        while all(child.poll() is None for child in children):
            time.sleep(0.5)
        return 1
    except KeyboardInterrupt:
        return 0
    finally:
        for child in children:
            if child.poll() is None:
                child.terminate()
        for child in children:
            try:
                child.wait(timeout=10)
            except subprocess.TimeoutExpired:
                child.kill()
        shutil.rmtree(var_dir, ignore_errors=True)


# The worker's job processes are spawned: they import this file again, as ``__mp_main__``.
if __name__ == "__mp_main__" and CLOCK_ENV in os.environ:
    _install_test_doubles()

if __name__ == "__main__":
    raise SystemExit(main())
