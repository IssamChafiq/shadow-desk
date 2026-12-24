"""How far each engine has been proven to trade like the reference.

The statuses are measured, never typed: the parity suite (``just test-parity``)
writes ``parity_status.json`` next to this module, and a normal suite run fails
when the file disagrees with what it measures.
"""

from __future__ import annotations

from functools import cache
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

STATUS_PATH = Path(__file__).with_name("parity_status.json")

ParityStatus = Literal["exact", "approximate", "failing", "pending"]


class ParityResult(BaseModel):
    """Parity of one strategy on one engine.

    ``exact``: every case made the same trades for the same money, within the
    thresholds. ``approximate``: a documented difference the engine cannot avoid
    (see ``note``). ``failing``: a result of this engine cannot be trusted to match.
    ``pending``: never measured.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    status: ParityStatus
    note: str
    datasets: int = 0
    """Test markets on which the strategy traded."""
    trades: int = 0
    """Fills compared, over all cases."""
    max_equity_gap_cents: int = 0
    """Largest difference of daily equity from the reference engine."""


class ParityFile(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    engine_versions: dict[str, str]
    results: dict[str, dict[str, ParityResult]]
    """By engine name, then strategy id (``stack`` for a composite)."""


@cache
def load_parity(path: Path) -> ParityFile:
    """The status file, empty when it has not been written yet."""
    if not path.is_file():
        return ParityFile(engine_versions={}, results={})
    return ParityFile.model_validate_json(path.read_text(encoding="utf-8"))


def parity_for(engine: str, strategy: str) -> ParityResult:
    if engine == "reference":
        return ParityResult(
            status="exact", note="The reference engine: the others are compared with it."
        )
    found = load_parity(STATUS_PATH).results.get(engine, {}).get(strategy)
    return found or ParityResult(status="pending", note="Not tested yet.")
