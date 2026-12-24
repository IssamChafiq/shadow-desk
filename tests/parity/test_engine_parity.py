"""Every engine makes the reference engine's trades (``just test-parity``).

No test here skips when an engine's library is missing: a missing engine is a
failed parity check.
"""

from __future__ import annotations

import pytest

from _support import parity
from _support.parity import Case, Measured
from shadowdesk.engines.parity import STATUS_PATH, load_parity
from shadowdesk.engines.registry import get_engine

pytestmark = pytest.mark.parity


@pytest.mark.parametrize("case", parity.CASES, ids=lambda c: c.id)
def test_engine_matches_the_reference(case: Case, measured: dict[Case, Measured]) -> None:
    measured[case] = Measured("failing")  # until proven otherwise, whatever goes wrong
    reference = parity.reference_result(case.strategy, case.dataset, case.timing)
    mine = get_engine(case.engine).run(parity.request(case.strategy, case.dataset, case.timing))
    trades = len(mine.fills)
    reason = parity.XFAILS.get(case)
    try:
        parity.assert_parity(mine, reference)
    except AssertionError:
        if reason is None:
            raise
        gap = parity.equity_gap_cents(mine, reference)
        measured[case] = Measured("approximate", reason, trades, gap)
        pytest.xfail(reason)
    assert reason is None, "this case now matches: remove it from XFAILS"
    measured[case] = Measured("exact", "", trades, parity.equity_gap_cents(mine, reference))


@pytest.mark.parametrize("strategy", parity.STRATEGIES)
def test_the_strategy_trades_on_two_datasets(strategy: str) -> None:
    """Parity of a strategy that never trades would prove nothing."""
    traded = [
        d
        for d in parity.DATASETS
        if parity.reference_result(strategy, d, parity.FillTiming.NEXT_OPEN).fills
    ]
    assert len(traded) >= 2, f"{strategy} trades on {traded} only"


def test_the_status_file_is_current(
    measured: dict[Case, Measured], request: pytest.FixtureRequest
) -> None:
    """Runs last: it needs every case's measurement."""
    write = request.config.getoption("--write-parity-status")
    if len(measured) < len(parity.CASES):
        assert not write, "the status file is written only when every case ran"
        pytest.skip("only part of the suite ran")
    found = parity.summarise(measured)
    if write:
        parity.write_status(found, STATUS_PATH)
        load_parity.cache_clear()
    assert parity.statuses(load_parity(STATUS_PATH)) == parity.statuses(found), (
        "parity_status.json is stale: uv run pytest -m parity --write-parity-status"
    )
