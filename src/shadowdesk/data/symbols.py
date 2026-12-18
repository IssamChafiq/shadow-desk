"""Ticker validation. Symbols become directory names, so the alphabet is strict."""

from __future__ import annotations

import re

#: Upper-case letters and digits, optionally with ``-`` (``BRK-B``) or a ``.XX`` exchange
#: suffix (``MC.PA``). Nothing that could escape a directory or break a partition path.
SYMBOL_RE = re.compile(r"^[A-Z0-9][A-Z0-9\-]{0,14}(\.[A-Z]{1,3})?$")


class InvalidSymbolError(ValueError):
    pass


def normalize_symbol(symbol: str) -> str:
    """Upper-case and validate a ticker; raise :class:`InvalidSymbolError` otherwise."""
    cleaned = symbol.strip().upper()
    if not SYMBOL_RE.fullmatch(cleaned):
        raise InvalidSymbolError(f"invalid symbol {symbol!r}")
    return cleaned
