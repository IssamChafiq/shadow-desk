"""Serve Shadow Desk on synthetic data for the Playwright smoke test (``just e2e``).

1. Creates a throwaway var directory in the system temp folder.
2. Seeds it with synthetic ``FAKE*`` bars and a ``fake_e2e`` universe, through
   the real ingest path (quality checks included) with an offline provider.
3. Runs the real API (serving the built UI) and the real job worker on port
   8765 against that directory, until stopped, then deletes it.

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


def seed(var_dir: Path) -> None:
    os.environ["SHADOWDESK_PATHS__VAR_DIR"] = str(var_dir)
    from _support.market import FakeProvider, utc
    from shadowdesk.data.universes import UniverseKind, UniverseSpec
    from shadowdesk.services import build_data_service
    from shadowdesk.settings import get_settings

    settings = get_settings()
    real_var = (ROOT / "var").resolve()
    if settings.paths.var_dir.resolve() == real_var:
        raise SystemExit("refusing to seed synthetic data into the project's var/ directory")
    start, end = dt.date(2010, 1, 4), dt.date(2024, 3, 28)
    provider = FakeProvider(
        bars={s: _bars(b, d, c, start, end) for s, (b, d, c) in SYMBOLS.items()}
    )
    service = build_data_service(
        settings, providers=lambda: [provider], clock=lambda: utc(2024, 3, 29, 22)
    )
    service.refresh(list(SYMBOLS), full=False, ctx=_Sink())
    service.universes.create_version(
        UniverseSpec(
            name="fake_e2e",
            kind=UniverseKind.ETF,
            description="Synthetic symbols for the end-to-end smoke test",
            symbols=list(SYMBOLS),
        ),
        end,
    )


def _remove_stale(prefix: str) -> None:
    """Delete directories left by earlier runs.

    Playwright stops this server by killing its process tree, so the cleanup
    in ``main`` does not run then. Only one server runs at a time (fixed port).
    """
    for stale in Path(tempfile.gettempdir()).glob(f"{prefix}*"):
        if stale.is_dir():
            shutil.rmtree(stale, ignore_errors=True)


def main() -> int:
    prefix = "shadowdesk-e2e-"
    _remove_stale(prefix)
    var_dir = Path(tempfile.mkdtemp(prefix=prefix))
    children: list[subprocess.Popen[bytes]] = []
    try:
        seed(var_dir)
        env = {
            **os.environ,
            "SHADOWDESK_PATHS__VAR_DIR": str(var_dir),
            "SHADOWDESK_API__PORT": str(PORT),
        }
        launcher = "from shadowdesk.cli import app; app()"
        for command in ("api", "worker"):
            children.append(
                # Fixed argv: this interpreter running our own CLI.
                subprocess.Popen([sys.executable, "-c", launcher, command], env=env, cwd=ROOT)  # noqa: S603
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


if __name__ == "__main__":
    raise SystemExit(main())
