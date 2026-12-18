from __future__ import annotations

import datetime as dt

import pytest
from typer.testing import CliRunner

from _support.market import FakeProvider, make_bars
from shadowdesk import cli
from shadowdesk.api import main


def test_ingest_command_refreshes_a_universe(monkeypatch: pytest.MonkeyPatch) -> None:
    bars = make_bars(dt.date(2024, 1, 2), dt.date(2024, 3, 28))
    provider = FakeProvider(bars={"FAKEA": bars})
    monkeypatch.setattr(main, "build_providers", lambda settings: [provider])
    runner = CliRunner()
    # A universe whose symbol the fake provider lacks: the command must fail loudly.
    result = runner.invoke(cli.app, ["ingest", "--universe", "core_etf_us"])
    assert result.exit_code == 1
    assert "Failed: SPY" in result.output


def test_ingest_command_unknown_universe() -> None:
    result = CliRunner().invoke(cli.app, ["ingest", "--universe", "nope"])
    assert result.exit_code != 0
