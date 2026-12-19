"""From one stepped session to the content of a journal entry.

The stepper returns live Python objects (fills, order records, positions). The
journal stores plain JSON, so every entry can be read back, hashed and shown
without the engine. Nothing here decides anything: it only describes what the
session did, what the account holds now and what it queued for tomorrow.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import math
from collections.abc import Mapping
from enum import Enum
from typing import Any

from shadowdesk.core.dataview import MarketPanel
from shadowdesk.engines.reference.stepper import EngineState, StepRecord
from shadowdesk.paper.models import EntryKind, JournalPayload

BAR_FIELDS = ("open", "high", "low", "close", "volume")


def to_jsonable(value: Any) -> Any:
    """Plain JSON data for engine objects: dates as ISO text, enums as values, NaN as null."""
    if value is None or isinstance(value, bool | int | str):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, Enum):
        return to_jsonable(value.value)
    if isinstance(value, dt.date):
        return value.isoformat()
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {f.name: to_jsonable(getattr(value, f.name)) for f in dataclasses.fields(value)}
    if isinstance(value, Mapping):
        return {str(k): to_jsonable(v) for k, v in value.items()}
    if isinstance(value, list | tuple | set | frozenset):
        return [to_jsonable(v) for v in value]
    if hasattr(value, "model_dump"):
        return to_jsonable(value.model_dump(mode="json"))
    raise TypeError(f"cannot journal a {type(value).__name__}")


def touched_symbols(record: StepRecord, state: EngineState) -> list[str]:
    """Symbols the session traded, held, queued, or applied a corporate action to."""
    symbols = {f.symbol for f in record.fills}
    symbols |= {o.intent.symbol for o in record.orders}
    symbols |= {p.symbol for p in record.positions}
    symbols |= {a.symbol for a in record.actions}
    symbols |= {i.symbol for i in state.pending}
    return sorted(symbols)


def bar_values(panel: MarketPanel, index: int, symbols: list[str]) -> dict[str, Any]:
    """The raw OHLCV the session was computed from, for each symbol in ``symbols``.

    ``None`` marks a field without a bar that day. These are the as-traded values
    (``raw_with_actions``), so the entry can be audited against a statement.
    """
    out: dict[str, Any] = {}
    for symbol in symbols:
        j = panel.symbol_index(symbol)
        out[symbol] = {name: to_jsonable(float(panel.raw[name][index, j])) for name in BAR_FIELDS}  # type: ignore[index]
    return out


def build_payload(
    *,
    record: StepRecord,
    state: EngineState,
    panel: MarketPanel,
    index: int,
    kind: EntryKind,
    backfilled: bool,
    previous_equity_cents: int,
    initial_capital_cents: int,
    code_version: str,
    data_revision_note: str | None = None,
) -> JournalPayload:
    """The entry for one stepped session.

    ``orders`` are the orders queued for the next open with the reason behind
    each; what already filled today is in ``fills``. ``metrics`` holds the day's
    deltas: return on the previous close and since inception, costs paid, trades
    done and orders skipped, corporate actions, engine warnings and the double-entry
    ledger entries the session posted (the snapshot keeps only balances).
    """
    point = record.equity
    if point is None:
        raise ValueError("a stepped session always has an equity point")
    equity = point.equity_cents
    metrics: dict[str, Any] = {
        "equity_change_cents": equity - previous_equity_cents,
        "daily_return": (equity / previous_equity_cents - 1.0) if previous_equity_cents else 0.0,
        "total_return": (equity / initial_capital_cents - 1.0) if initial_capital_cents else 0.0,
        "trades": len(record.fills),
        "commission": sum(f.commission for f in record.fills),
        "slippage_cost": sum(f.slippage_cost for f in record.fills),
        "skipped_orders": [to_jsonable(o) for o in record.orders if o.status == "skipped"],
        "actions": to_jsonable(record.actions),
        "warnings": [message for message, _ in record.warnings],
        "ledger_entries": to_jsonable(record.ledger_entries),
    }
    return JournalPayload(
        session_date=record.session,
        kind=kind,
        backfilled=backfilled,
        fills=to_jsonable(record.fills),
        orders=[i.model_dump(mode="json") for i in state.pending],
        positions=to_jsonable(record.positions),
        equity=to_jsonable(point),
        metrics=metrics,
        bars=bar_values(panel, index, touched_symbols(record, state)),
        snapshot=state.model_dump(mode="json"),
        code_version=code_version,
        data_revision_note=data_revision_note,
    )
