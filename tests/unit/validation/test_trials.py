"""Trial registry: counts, Sharpe dispersion, the run store's numbering and the migration."""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np
import polars as pl
import pytest
from alembic import command
from sqlalchemy import event

from shadowdesk.analytics.metrics import Metrics
from shadowdesk.core.config import RunConfig
from shadowdesk.core.types import FillTiming
from shadowdesk.data.schema import PriceBasis
from shadowdesk.db.engine import Database
from shadowdesk.db.migrate import alembic_config, current_revision, upgrade
from shadowdesk.runs.models import CostTotals, RunAssumptions, RunRecord, RunStatus
from shadowdesk.runs.store import RunStore
from shadowdesk.settings import get_settings
from shadowdesk.validation.context import TrialContexts
from shadowdesk.validation.trials import TrialRegistry, TrialSource, TrialStats

NOW = dt.datetime(2026, 1, 5, 12, tzinfo=dt.UTC)


def _record(number: int, family: str, sharpe: float | None = 1.0) -> RunRecord:
    """A minimal stored run: only the fields the index and the registry read matter."""
    return RunRecord(
        run_id=f"r-20260105-120000-{number:06x}",
        status=RunStatus.COMPLETED,
        created_at=NOW + dt.timedelta(seconds=number),
        duration_s=1.0,
        app_version="test",
        config=RunConfig(
            strategy="buy_and_hold",
            symbols=["FAKEA"],
            start=dt.date(2024, 1, 2),
            end=dt.date(2024, 12, 31),
        ),
        config_hash=f"hash{number}",
        data_snapshot_hash="snapshot",
        universe=None,
        symbols=["FAKEA"],
        excluded=[],
        first_session=dt.date(2024, 1, 2),
        last_session=dt.date(2024, 12, 31),
        sessions=252,
        warmup_sessions=0,
        initial_capital=1000.0,
        final_equity=1100.0,
        assumptions=RunAssumptions(
            engine="reference",
            price_basis=PriceBasis.ADJUSTED,
            fill_timing=FillTiming.NEXT_OPEN,
            fill_timing_label="next open",
            commission="none",
            slippage="none",
            frictionless=True,
            rebalance_band=0.02,
            fractional_shares=True,
            shorting="off",
            gross_cap=1.0,
            risk_free="none (0%)",
            trial_count=0,
            research_family=family,
        ),
        metrics=Metrics.model_construct(sharpe=sharpe),
        benchmark=None,
        costs=CostTotals(commissions=0, slippage=0, borrow=0, dividends=0, interest=0),
        ledger_entries=0,
        warnings=[],
    )


@pytest.fixture
def store(db: Database) -> RunStore:
    return RunStore(get_settings().paths.db_path.parent / "runs", db)


def _rows(db: Database, sql: str) -> list[tuple[object, ...]]:
    with db.read() as conn:
        return [tuple(row) for row in conn.exec_driver_sql(sql)]


def test_add_returns_the_family_count(db: Database) -> None:
    with db.write() as conn:
        counts = [
            TrialRegistry.add(
                conn,
                family=family,
                source=TrialSource.RUN,
                source_id="x",
                config_hash="h",
                sharpe=None,
                post_vault=False,
                now=NOW,
            )
            for family in ("a", "a", "b", "a")
        ]
    assert counts == [1, 2, 1, 3]


def test_stats(db: Database) -> None:
    registry = TrialRegistry(db)
    sharpes = [0.4, None, 1.3, -0.2]
    items = [(f"h{i}", s) for i, s in enumerate(sharpes)]
    registry.record_many("a", TrialSource.SWEEP, "s", items, post_vault=True, now=NOW)
    registry.record_many(
        "b", TrialSource.WALK_FORWARD, "s", [("h", 1.0)], post_vault=False, now=NOW
    )
    registry.record_many("c", TrialSource.SWEEP, "s", [], post_vault=False, now=NOW)

    stats = registry.stats(["a", "b", "c"])
    daily = np.array([0.4, 1.3, -0.2]) / np.sqrt(252)
    assert stats["a"].count == 4
    assert stats["a"].daily_variance == pytest.approx(np.var(daily, ddof=1))
    assert stats["b"] == TrialStats("b", 1, None)
    assert stats["c"] == TrialStats("c", 0, None)
    assert registry.stats([]) == {}
    assert _rows(db, "SELECT DISTINCT source, post_vault FROM trials ORDER BY source") == [
        ("sweep", 1),
        ("walk_forward", 0),
    ]


def test_save_records_a_trial_counted_with_study_trials(db: Database, store: RunStore) -> None:
    TrialRegistry(db).record_many(
        "a", TrialSource.SWEEP, "s", [("h", 0.1), ("i", 0.2)], post_vault=False, now=NOW
    )
    saved = store.save(_record(1, "a", 0.7), {}, post_vault=True)

    assert saved.assumptions.trial_count == 3 and store.count_family("a") == 3
    assert store.count(family="a") == 1
    assert "post_vault" not in (store.path(saved.run_id) / "run.json").read_text(encoding="utf-8")
    assert _rows(db, "SELECT post_vault FROM runs") == [(1,)]
    assert _rows(db, "SELECT sharpe, config_hash, post_vault FROM trials WHERE source = 'run'") == [
        (0.7, "hash1", 1)
    ]


class _FailingFrame(pl.DataFrame):
    def write_parquet(self, *args: object, **kwargs: object) -> None:
        raise OSError("disk full")


def test_failed_save_leaves_no_run_and_no_trial(db: Database, store: RunStore) -> None:
    with pytest.raises(OSError, match="disk full"):
        store.save(_record(1, "a"), {"equity": _FailingFrame()})
    assert _rows(db, "SELECT * FROM runs") == [] and _rows(db, "SELECT * FROM trials") == []
    assert store.save(_record(2, "a"), {}).assumptions.trial_count == 1


def test_sync_index_registers_each_run_once(db: Database, store: RunStore) -> None:
    saved = store.save(_record(1, "a"), {})
    with db.write() as conn:
        conn.exec_driver_sql("DELETE FROM runs")
        conn.exec_driver_sql("DELETE FROM trials")
    assert store.sync_index() == 1 and store.count_family("a") == 1
    with db.write() as conn:
        conn.exec_driver_sql("DELETE FROM runs")  # the trial survives a lost index
    assert store.sync_index() == 1 and store.count_family("a") == 1
    assert _rows(db, "SELECT source_id FROM trials") == [(saved.run_id,)]


@pytest.fixture
def old_db(tmp_path: Path) -> Iterator[Database]:
    """A database at the revision before the trial registry."""
    database = Database(tmp_path / "old.db")
    config = alembic_config()
    with database.write() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "0003")
    yield database
    database.dispose()


def test_migration_keeps_trial_numbers(old_db: Database, tmp_path: Path) -> None:
    with old_db.write() as conn:
        for number, family, sharpe in ((1, "a", 0.5), (2, "b", None), (3, "a", 1.5)):
            conn.exec_driver_sql(
                "INSERT INTO runs (run_id, created_at, strategy, research_family, engine,"
                " price_basis, config_hash, trial_number, status, sharpe)"
                " VALUES (?, ?, 's', ?, 'e', 'p', 'h', 1, 'completed', ?)",
                (f"r{number}", f"2026-01-0{number} 00:00:00.000000", family, sharpe),
            )
    assert upgrade(old_db) == "0005"

    assert _rows(old_db, "SELECT source, source_id, sharpe, created_at FROM trials") == [
        ("run", "r1", 0.5, "2026-01-01 00:00:00.000000"),
        ("run", "r2", None, "2026-01-02 00:00:00.000000"),
        ("run", "r3", 1.5, "2026-01-03 00:00:00.000000"),
    ]
    assert _rows(old_db, "SELECT DISTINCT post_vault FROM runs") == [(0,)]
    store = RunStore(tmp_path / "runs", old_db)
    assert store.save(_record(4, "a"), {}).assumptions.trial_count == 3
    assert store.save(_record(5, "b"), {}).assumptions.trial_count == 2

    config = alembic_config()
    with old_db.write() as conn:
        config.attributes["connection"] = conn
        command.downgrade(config, "0003")
    assert current_revision(old_db) == "0003"
    tables = {str(r[0]) for r in _rows(old_db, "SELECT name FROM sqlite_master")}
    assert not tables & {"trials", "studies", "vault_unlocks"}
    assert "post_vault" not in {r[1] for r in _rows(old_db, "PRAGMA table_info(runs)")}


METRICS = Metrics(sharpe=1.4, sessions=500, skewness=-0.3, kurtosis=1.5, psr=0.97)


def test_context_deflates_with_the_family_trials(db: Database) -> None:
    registry = TrialRegistry(db)
    contexts = TrialContexts(registry)
    registry.record_many("a", TrialSource.RUN, "r", [("h", 1.4)], post_vault=False, now=NOW)
    one = contexts.for_metrics("a", METRICS, False)
    assert one.expected_max_sharpe == 0.0 and one.dsr is not None

    items: list[tuple[str, float | None]] = [(f"h{i}", 0.2 * i) for i in range(9)]
    registry.record_many("a", TrialSource.SWEEP, "s", items, post_vault=False, now=NOW)
    many = contexts.for_metrics("a", METRICS, False)
    assert many.trial_count == 10 and many.expected_max_sharpe is not None
    assert many.expected_max_sharpe > 0.5  # annualised: a daily one would be far below
    assert many.dsr is not None and many.dsr < one.dsr

    without = contexts.for_metrics("a", Metrics(), False)
    assert without.dsr is None and without.expected_max_sharpe == many.expected_max_sharpe


def test_for_runs_on_50_runs_queries_the_trials_once(db: Database) -> None:
    store = RunStore(get_settings().paths.db_path.parent / "runs", db)
    records = [
        store.save(
            _record(n, f"family{n % 3}", 0.1 * n).model_copy(update={"metrics": METRICS}), {}
        )
        for n in range(50)
    ]
    statements: list[str] = []

    def log(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        statements.append(statement)

    event.listen(db.engine, "before_cursor_execute", log)
    contexts = TrialContexts(TrialRegistry(db)).for_runs(records)
    event.remove(db.engine, "before_cursor_execute", log)

    assert len([s for s in statements if "trials" in s]) == 1
    assert len(contexts) == 50
    assert {c.trial_count for c in contexts.values()} == {16, 17}
    assert all(c.dsr is not None for c in contexts.values())
