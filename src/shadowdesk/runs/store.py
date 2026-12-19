"""File-based run storage: ``var/results/runs/<run_id>/``.

Each run directory holds ``run.json`` (the :class:`RunRecord`) and one Parquet
file per table: equity, fills, orders, targets, positions, actions and ledger.
``run.json`` is written last, so a directory without it is an incomplete run
and is ignored.
"""

from __future__ import annotations

import functools
import json
import math
import re
from collections.abc import Mapping
from pathlib import Path

import polars as pl

from shadowdesk.core.ledger import JournalEntry
from shadowdesk.data.store import atomic_write_text
from shadowdesk.engines.base import RunResult
from shadowdesk.runs.models import RunRecord

RUN_ID_RE = re.compile(r"^r-\d{8}-\d{6}-[0-9a-f]{6}$")
TABLES = ("equity", "fills", "orders", "targets", "positions", "actions", "ledger")


class RunNotFoundError(KeyError):
    pass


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
    }


class RunStore:
    def __init__(self, root: Path) -> None:
        self.root = root

    def path(self, run_id: str) -> Path:
        if not RUN_ID_RE.match(run_id):
            raise RunNotFoundError(run_id)
        return self.root / run_id

    def save(self, record: RunRecord, frames: dict[str, pl.DataFrame]) -> None:
        directory = self.path(record.run_id)
        directory.mkdir(parents=True, exist_ok=True)
        for name, frame in frames.items():
            frame.write_parquet(directory / f"{name}.parquet")
        atomic_write_text(record.model_dump_json(indent=2), directory / "run.json")

    def load(self, run_id: str) -> RunRecord:
        path = self.path(run_id) / "run.json"
        if not path.is_file():
            raise RunNotFoundError(run_id)
        return RunRecord.model_validate_json(path.read_text(encoding="utf-8"))

    def table(self, run_id: str, name: str) -> pl.DataFrame:
        if name not in TABLES:
            raise KeyError(name)
        self.load(run_id)  # only complete runs
        return pl.read_parquet(self.path(run_id) / f"{name}.parquet")

    def list(self) -> list[RunRecord]:
        if not self.root.is_dir():
            return []
        records = []
        for directory in self.root.iterdir():
            if RUN_ID_RE.match(directory.name) and (directory / "run.json").is_file():
                records.append(self.load(directory.name))
        records.sort(key=lambda r: r.created_at, reverse=True)
        return records

    def count_family(self, family: str) -> int:
        return sum(1 for r in self.list() if r.assumptions.research_family == family)
