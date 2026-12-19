"""Rebalance calendars that strategies can follow without looking ahead."""

from __future__ import annotations

from shadowdesk.core.dataview import DataView
from shadowdesk.strategies.sdk import StrategyState

_KEY = "last_rebalance_month"


def monthly_due(view: DataView, state: StrategyState) -> bool:
    """True on the first decision of each calendar month (and on the very first one).

    "Monthly" means: rebalance at the close of the first session we see in a new
    month. Knowing that a session is the *last* of its month would need tomorrow's
    date; the first session of a month only needs today's, so this rule cannot
    peek. A strategy calls :func:`mark_rebalanced` once it has actually traded,
    so a decision skipped for lack of history is retried the next session.
    """
    month = (view.as_of.year, view.as_of.month)
    return bool(state.values.get(_KEY) != month)


def mark_rebalanced(view: DataView, state: StrategyState) -> None:
    state.values[_KEY] = (view.as_of.year, view.as_of.month)
