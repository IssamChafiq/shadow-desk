"""Run storage: files for the results, SQLite for the index.

Each run directory ``var/results/runs/<run_id>/`` holds ``run.json`` (the
:class:`RunRecord`) and one Parquet file per table: equity, fills, orders,
targets, positions, actions and ledger. ``run.json`` is written last, so a
directory without it is an incomplete run and is ignored.

The ``runs`` table indexes them for listing and filtering, and allocates each
run's trial number within its research family. The run row and its
trial are inserted in one ``BEGIN IMMEDIATE`` transaction, so runs saved at the
same time by different worker processes get distinct, consecutive numbers. The
number is the family's size in the trial registry, which also counts the
configurations tried by studies.
"""

from __future__ import annotations

import functools
import json
import math
import re
from collections.abc import Mapping
from enum import StrEnum
from pathlib import Path

import polars as pl
from sqlalchemy import (
    ColumnElement,
    Connection,
    delete,
    func,
    insert,
    literal_column,
    or_,
    select,
    update,
)

from shadowdesk.core.ledger import JournalEntry
from shadowdesk.data.store import atomic_write_text
from shadowdesk.db.engine import Database
from shadowdesk.db.models import RunIndex, TrialRow
from shadowdesk.engines.base import RunResult
from shadowdesk.log import get_logger
from shadowdesk.runs.models import RunRecord
from shadowdesk.validation.trials import TrialRegistry, TrialSource

log = get_logger(__name__)

RUN_ID_RE = re.compile(r"^r-\d{8}-\d{6}-[0-9a-f]{6}$")
TABLES = ("equity", "fills", "orders", "targets", "positions", "actions", "ledger", "stack")

STACK_SCHEMA = {"session": pl.Date, "key": pl.String, "value": pl.Float64}
"""Long format of a composite run's trace: one row per session and traced number."""


class RunNotFoundError(KeyError):
    pass


class RunSort(StrEnum):
    """Orders of the run list: newest first, or best Sharpe first (runs without one last)."""

    CREATED_AT = "created_at"
    SHARPE = "sharpe"


@functools.lru_cache(maxsize=256)
def _json_key(key: str) -> str:
    return json.dumps(key)


def _json_numbers(values: Mapping[str, float]) -> str:
    """Compact JSON for a flat ``name -> number`` dict (non-finite numbers become null)."""
    parts = [
        f"{_json_key(k)}:{repr(float(v)) if math.isfinite(v) else 'null'}"
        for k, v in sorted(values.items())
    ]
    return "{" + ",".join(parts) + "}"


def _ledger_frame(entries: list[JournalEntry]) -> pl.DataFrame:
    rows = [
        (e.entry_id, e.session, e.memo, p.account, p.debit / 100, p.credit / 100)
        for e in entries
        for p in e.postings
    ]
    return pl.DataFrame(
        rows,
        schema={
            "entry_id": pl.Int64,
            "session": pl.Date,
            "memo": pl.String,
            "account": pl.String,
            "debit": pl.Float64,
            "credit": pl.Float64,
        },
        orient="row",
    )


def result_frames(
    result: RunResult, benchmark_equity: list[float | None]
) -> dict[str, pl.DataFrame]:
    """The run's tables, in currency units (the ledger's cents divided by 100)."""
    equity = pl.DataFrame(
        {
            "session": [p.session for p in result.equity],
            "equity": [p.equity_cents / 100 for p in result.equity],
            "cash": [p.cash_cents / 100 for p in result.equity],
            "gross_exposure": [p.gross_exposure for p in result.equity],
            "net_exposure": [p.net_exposure for p in result.equity],
            "benchmark_equity": benchmark_equity,
        },
        schema_overrides={"benchmark_equity": pl.Float64},
    )
    fills = pl.DataFrame(
        {
            "session": [f.session for f in result.fills],
            "symbol": [f.symbol for f in result.fills],
            "side": [f.side.value for f in result.fills],
            "quantity": [f.quantity for f in result.fills],
            "reference_price": [f.reference_price for f in result.fills],
            "fill_price": [f.fill_price for f in result.fills],
            "commission": [f.commission for f in result.fills],
            "slippage_cost": [f.slippage_cost for f in result.fills],
            "decided_on": [f.decided_on for f in result.fills],
            "reason": [f.reason for f in result.fills],
        },
        schema_overrides={"session": pl.Date, "decided_on": pl.Date, "quantity": pl.Float64},
    )
    orders = pl.DataFrame(
        {
            "decided_on": [o.intent.decided_on for o in result.orders],
            "symbol": [o.intent.symbol for o in result.orders],
            "side": [o.intent.side.value for o in result.orders],
            "target_weight": [o.intent.target_weight for o in result.orders],
            "current_weight": [o.intent.current_weight for o in result.orders],
            "est_quantity": [o.intent.est_quantity for o in result.orders],
            "status": [o.status for o in result.orders],
            "filled_quantity": [o.filled_quantity for o in result.orders],
            "session": [o.session for o in result.orders],
            "note": [o.note for o in result.orders],
            "reason": [o.intent.reason for o in result.orders],
        },
        schema_overrides={"decided_on": pl.Date, "session": pl.Date},
    )
    targets = pl.DataFrame(
        {
            "as_of": [t.as_of for t in result.targets],
            "symbol": [t.symbol for t in result.targets],
            "weight": [t.weight for t in result.targets],
            "reason": [t.reason for t in result.targets],
            "diagnostics": [_json_numbers(t.diagnostics) for t in result.targets],
        },
        schema_overrides={"as_of": pl.Date, "weight": pl.Float64},
    )
    positions = pl.DataFrame(
        {
            "session": [p.session for p in result.positions],
            "symbol": [p.symbol for p in result.positions],
            "quantity": [p.quantity for p in result.positions],
            "price": [p.price for p in result.positions],
            "value": [p.value_cents / 100 for p in result.positions],
            "weight": [p.weight for p in result.positions],
        },
        schema_overrides={"session": pl.Date, "quantity": pl.Float64},
    )
    actions = pl.DataFrame(
        {
            "session": [a.session for a in result.actions],
            "symbol": [a.symbol for a in result.actions],
            "type": [a.kind for a in result.actions],
            "value": [a.value for a in result.actions],
            "detail": [a.detail for a in result.actions],
            "cash": [a.cash_cents / 100 for a in result.actions],
        },
        schema_overrides={"session": pl.Date, "value": pl.Float64, "cash": pl.Float64},
    )
    return {
        "equity": equity,
        "fills": fills,
        "orders": orders,
        "targets": targets,
        "positions": positions,
        "actions": actions,
        "ledger": _ledger_frame(result.ledger.entries),
        "stack": pl.DataFrame(
            {
                "session": [p.session for p in result.stack for _ in p.values],
                "key": [k for p in result.stack for k in p.values],
                "value": [v for p in result.stack for v in p.values.values()],
            },
            schema=STACK_SCHEMA,
        ),
    }


def _uses(strategy_id: str) -> ColumnElement[bool]:
    """Runs of ``strategy_id`` on its own or as a sleeve of a composite run."""
    as_sleeve = RunIndex.sleeves.contains(f",{strategy_id},", autoescape=True)
    return or_(RunIndex.strategy == strategy_id, as_sleeve)


class IndexStatus:
    SAVING = "saving"
    COMPLETED = "completed"


class RunStore:
    def __init__(self, root: Path, db: Database) -> None:
        self.root = root
        self.db = db

    def path(self, run_id: str) -> Path:
        if not RUN_ID_RE.match(run_id):
            raise RunNotFoundError(run_id)
        return self.root / run_id

    def save(
        self, record: RunRecord, frames: dict[str, pl.DataFrame], *, post_vault: bool = False
    ) -> RunRecord:
        """Allocate the trial number, write the files, and return the stored record.

        ``post_vault`` marks a run made after the vault was unlocked; it is kept in
        the index and the trial registry, not in ``run.json``.
        """
        trial = self._reserve(record, post_vault)
        record = record.model_copy(
            update={"assumptions": record.assumptions.model_copy(update={"trial_count": trial})}
        )
        try:
            directory = self.path(record.run_id)
            directory.mkdir(parents=True, exist_ok=True)
            for name, frame in frames.items():
                frame.write_parquet(directory / f"{name}.parquet")
            atomic_write_text(record.model_dump_json(indent=2), directory / "run.json")
        except BaseException:
            with self.db.write() as conn:
                conn.execute(delete(RunIndex).where(RunIndex.run_id == record.run_id))
                conn.execute(
                    delete(TrialRow).where(
                        TrialRow.source == TrialSource.RUN, TrialRow.source_id == record.run_id
                    )
                )
            raise
        with self.db.write() as conn:
            conn.execute(
                update(RunIndex)
                .where(RunIndex.run_id == record.run_id)
                .values(status=IndexStatus.COMPLETED)
            )
        return record

    def load(self, run_id: str) -> RunRecord:
        path = self.path(run_id) / "run.json"
        if not path.is_file():
            raise RunNotFoundError(run_id)
        return RunRecord.model_validate_json(path.read_text(encoding="utf-8"))

    def table(self, run_id: str, name: str) -> pl.DataFrame:
        if name not in TABLES:
            raise KeyError(name)
        self.load(run_id)  # only complete runs
        path = self.path(run_id) / f"{name}.parquet"
        if name == "stack" and not path.is_file():
            return pl.DataFrame(schema=STACK_SCHEMA)  # older runs
        return pl.read_parquet(path)

    def list(
        self,
        *,
        strategy: str | None = None,
        family: str | None = None,
        uses: str | None = None,
        limit: int = 100,
        offset: int = 0,
        sort: RunSort = RunSort.CREATED_AT,
    ) -> list[RunRecord]:
        """Stored runs, most recent first (or by ``sort``)."""
        query = select(RunIndex.run_id).where(RunIndex.status == IndexStatus.COMPLETED)
        if strategy:
            query = query.where(RunIndex.strategy == strategy)
        if family:
            query = query.where(RunIndex.research_family == family)
        if uses:
            query = query.where(_uses(uses))
        if sort is RunSort.SHARPE:
            query = query.order_by(RunIndex.sharpe.is_(None), RunIndex.sharpe.desc())
        query = query.order_by(RunIndex.created_at.desc(), literal_column("rowid").desc())
        with self.db.read() as conn:
            ids = list(conn.execute(query.limit(limit).offset(offset)).scalars())
        records = []
        for run_id in ids:
            try:
                records.append(self.load(run_id))
            except RunNotFoundError:
                log.warning("run_index_orphan", run_id=run_id)
        return records

    def count(
        self, *, strategy: str | None = None, family: str | None = None, uses: str | None = None
    ) -> int:
        query = select(func.count()).where(RunIndex.status == IndexStatus.COMPLETED)
        if strategy:
            query = query.where(RunIndex.strategy == strategy)
        if family:
            query = query.where(RunIndex.research_family == family)
        if uses:
            query = query.where(_uses(uses))
        with self.db.read() as conn:
            return int(conn.execute(query).scalar_one())

    def count_family(self, family: str) -> int:
        """Configurations tried in ``family``: the multiple-testing count behind its results.

        Comes from the trial registry, so it includes study trials and a run that
        is still saving.
        """
        return TrialRegistry(self.db).stats([family])[family].count

    def sync_index(self) -> int:
        """Index run directories written before the database existed; idempotent."""
        if not self.root.is_dir():
            return 0
        with self.db.read() as conn:
            known = set(conn.execute(select(RunIndex.run_id)).scalars())
        added = 0
        for directory in sorted(self.root.iterdir()):
            if directory.name in known or not RUN_ID_RE.match(directory.name):
                continue
            if not (directory / "run.json").is_file():
                continue
            record = self.load(directory.name)
            with self.db.write() as conn:
                conn.execute(
                    insert(RunIndex).values(
                        **self._index_values(record),
                        trial_number=record.assumptions.trial_count,
                        status=IndexStatus.COMPLETED,
                    )
                )
                # A rebuilt index may find the run's trial still registered: count it once.
                counted = conn.execute(
                    select(TrialRow.id).where(
                        TrialRow.source == TrialSource.RUN, TrialRow.source_id == record.run_id
                    )
                ).first()
                if counted is None:
                    self._add_trial(conn, record, post_vault=False)
            added += 1
        if added:
            log.info("run_index_synced", added=added)
        return added

    # ------------------------------------------------------------------ internals

    @staticmethod
    def _index_values(record: RunRecord) -> dict[str, object]:
        return {
            "run_id": record.run_id,
            "created_at": record.created_at,
            "strategy": record.config.strategy,
            "research_family": record.assumptions.research_family,
            "universe": record.universe.name if record.universe else None,
            "engine": record.assumptions.engine,
            "price_basis": record.assumptions.price_basis.value,
            "config_hash": record.config_hash,
            "sharpe": record.metrics.sharpe,
            "sleeves": (
                "," + ",".join(s.strategy for s in record.config.sleeves) + ","
                if record.config.sleeves
                else None
            ),
        }

    @staticmethod
    def _add_trial(conn: Connection, record: RunRecord, *, post_vault: bool) -> int:
        return TrialRegistry.add(
            conn,
            family=record.assumptions.research_family,
            source=TrialSource.RUN,
            source_id=record.run_id,
            config_hash=record.config_hash,
            sharpe=record.metrics.sharpe,
            post_vault=post_vault,
            now=record.created_at,
        )

    def _reserve(self, record: RunRecord, post_vault: bool) -> int:
        with self.db.write() as conn:
            trial = self._add_trial(conn, record, post_vault=post_vault)
            conn.execute(
                insert(RunIndex).values(
                    **self._index_values(record),
                    trial_number=trial,
                    status=IndexStatus.SAVING,
                    post_vault=post_vault,
                )
            )
        return trial
