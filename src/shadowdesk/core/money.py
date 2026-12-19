"""Money arithmetic: the ledger counts integer cents, never floats.

Prices and quantities are floats, because that is how market data arrives.
Every amount that enters the ledger is converted to whole cents once, with
half-up rounding, the way a broker statement rounds. Sums of integers are
exact, so the books balance to the cent forever instead of drifting by
floating-point noise.
"""

from __future__ import annotations

import math
from decimal import ROUND_HALF_UP, Decimal

_ONE = Decimal(1)
_HUNDRED = Decimal(100)


def to_cents(amount: float) -> int:
    """Round a currency amount to whole cents, half away from zero.

    ``repr`` gives the shortest decimal that round-trips to the same float, so
    ``to_cents(4.94999)`` sees ``4.94999`` and not a long binary expansion. The
    fast path handles every amount that is clearly not near a half cent; the
    exact decimal path decides the near-ties.
    """
    if not math.isfinite(amount):
        raise ValueError(f"cannot convert {amount} to cents")
    scaled = amount * 100.0
    # Below 1e9 cents the float error of ``scaled`` is under 3e-7 cents, so any
    # value farther than 1e-6 from a half cent rounds the same way both paths.
    if abs(scaled) < 1e9 and abs(abs(scaled) % 1.0 - 0.5) > 1e-6:
        return int(math.copysign(math.floor(abs(scaled) + 0.5), scaled))
    return int((Decimal(repr(amount)) * _HUNDRED).quantize(_ONE, rounding=ROUND_HALF_UP))


def scale_cents(cents: int, numerator: float, denominator: float) -> int:
    """``cents * numerator / denominator`` rounded half-up (cost relief on partial closes)."""
    if denominator == 0:
        raise ZeroDivisionError("scale_cents denominator is zero")
    value = Decimal(cents) * Decimal(repr(numerator)) / Decimal(repr(denominator))
    return int(value.quantize(_ONE, rounding=ROUND_HALF_UP))


def from_cents(cents: int) -> float:
    """Cents back to currency units, for reports and metrics (never for bookkeeping)."""
    return cents / 100
