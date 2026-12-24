"""The reference engine's results are frozen: a digest of every run's books.

Each case hashes what a run produced (fills, orders in list order, equity points,
corporate actions and ledger entries) on the synthetic market. A refactor of the
engine must leave every digest unchanged. A digest that differs means behaviour
changed: find the cause, never re-record a value to make the test pass.

The last test covers the stepper's phases, which other engines drive themselves.
"""

from __future__ import annotations

import datetime as dt
import hashlib
from dataclasses import fields, is_dataclass
from enum import Enum
from typing import Any

import pytest
from pydantic import BaseModel

from _support.panels import synthetic_market
from lookahead.test_truncation import ACTIVE_PARAMS, _desk_like
from shadowdesk.core.dataview import MarketPanel
from shadowdesk.core.execution import ExecutionConfig
from shadowdesk.core.types import FillTiming
from shadowdesk.data.schema import PriceBasis
from shadowdesk.engines.base import EngineRequest, RunResult
from shadowdesk.engines.reference import ReferenceEngine
from shadowdesk.engines.reference.stepper import AccountView, Stepper
from shadowdesk.strategies.overlays.stack import StackParams
from shadowdesk.strategies.sdk import get_strategy, parse_params

STACK = "stack"
CASES = [*sorted(ACTIVE_PARAMS), "buy_and_hold", STACK]

DIGESTS: dict[str, str] = {
    "bollinger_mr|next_open|adjusted": (
        "2aeb12712c7f945dd5b8ea33eee5aac2d1d436c55db3c6c5520d1eb4038a3bc3"
    ),
    "bollinger_mr|next_open|raw_with_actions": (
        "2ed89be6b7587e28908aab2ee88a55ce117814fee046dc400034aa6953110777"
    ),
    "bollinger_mr|same_close|adjusted": (
        "8a6dd02ca206ea122fe06ef72f25b955583584f812ed6571ca1e2b487dcdc999"
    ),
    "bollinger_mr|same_close|raw_with_actions": (
        "59405137f63d7d498cd09d3bab770d5b0436dfcde9198858ced538b52fdfad81"
    ),
    "dual_momentum|next_open|adjusted": (
        "46b073e7bb49f0b980caf24d161ee4ccfe899996a24323ebe31825eb2487bd28"
    ),
    "dual_momentum|next_open|raw_with_actions": (
        "78090e04afc09ecbc3bcd20b42116e991935bd524694a0d515a2f88e5d4472cf"
    ),
    "dual_momentum|same_close|adjusted": (
        "6155136176117d1c265d3b379d86556d478f0841a4633f08140b0998d215d694"
    ),
    "dual_momentum|same_close|raw_with_actions": (
        "eec7d78366a46f9dcc0ff2b98ac9034f4f2d572c3a907eb6cac754a4765d943a"
    ),
    "pairs_coint|next_open|adjusted": (
        "e7a8135ad40a385103c3b6d037cd34ecc3706b6f74bf002ea96a9fdb01b18249"
    ),
    "pairs_coint|next_open|raw_with_actions": (
        "350275ed7f59538c59d3a58969d35262e46b662571b315611727c5de1b3e019e"
    ),
    "pairs_coint|same_close|adjusted": (
        "1faa49ef2fcf1c8ab3635718d089e6df245c40a2f5fa43d59230e46dfc98eef8"
    ),
    "pairs_coint|same_close|raw_with_actions": (
        "f3dc7818642f4b690ef53e8994f19bb35fd772958d06dd02d7b5a76dbf354506"
    ),
    "risk_parity|next_open|adjusted": (
        "7880443482278a2cfc4890efe9a78a0356ac86cb891a3d47c65b05e418bc8c0d"
    ),
    "risk_parity|next_open|raw_with_actions": (
        "890ed67c0b06c46ff25e959813c0130824d0df7b5d5c717d63b806b54960ea35"
    ),
    "risk_parity|same_close|adjusted": (
        "21d4734bceee32eaf86f10aeaf7d3c0c7fd23e356f8b5c9b2e6edb1fd1e0cd9a"
    ),
    "risk_parity|same_close|raw_with_actions": (
        "c91c10f26c14205db410330860c7396dea6d48de7f3aeef929427281b7dafa58"
    ),
    "rsi2_mr|next_open|adjusted": (
        "1738475ace86d001d849a005da5fa30a4cef47ff9557a5e398436d0321a1b1c2"
    ),
    "rsi2_mr|next_open|raw_with_actions": (
        "791dbc9f16785b753e4562c814ebe57b3c84cb3ac64617ea35bbd93c8c88e3a1"
    ),
    "rsi2_mr|same_close|adjusted": (
        "586668536a0ef70eaefc6ea9d0956dcf01147fe0686c6dfe3e7c2591d53c5100"
    ),
    "rsi2_mr|same_close|raw_with_actions": (
        "5b862e079d3c167c5cabcb39c5e1e2752ff50cc78393c2d1eb24e0514f6c73a7"
    ),
    "sma_cross|next_open|adjusted": (
        "548389e3708cf8b028bd0373795cb9a4036c3e8b63986153a13f7acc8a23f0ad"
    ),
    "sma_cross|next_open|raw_with_actions": (
        "29e5ab1f127367781b3a4046d4b18e1b95068709308865a4d865252cd6a86870"
    ),
    "sma_cross|same_close|adjusted": (
        "a4ae20e7110b08eb610840f7271a4e9a34c7510dbffb9dc97fe153f26d89f621"
    ),
    "sma_cross|same_close|raw_with_actions": (
        "ace2639408edfad59b509d99fb5ef645354267ac1c1d983994b64f2839417c85"
    ),
    "ts_momentum|next_open|adjusted": (
        "9be40a7149de5d7e6b2a7203115a5d03231dddd6af91a55fe9a004f97204ca7a"
    ),
    "ts_momentum|next_open|raw_with_actions": (
        "23130313e374dafcb69cfcb4ba8333f4019cff9b350bb0e8e70b03206111130d"
    ),
    "ts_momentum|same_close|adjusted": (
        "d8189ce70aa21de788ac0e55a0cd9040ef7d6ce4cdf610c87e6b0a172feb9fa4"
    ),
    "ts_momentum|same_close|raw_with_actions": (
        "8e15653417bc02da5767a91b6a8244b86f188676c88514e2622412352399c512"
    ),
    "xs_momentum|next_open|adjusted": (
        "ddab812c471ca04da2db17fbc8f3d634b6550b82b37cbc5ce42432c146226262"
    ),
    "xs_momentum|next_open|raw_with_actions": (
        "1fe885497b3fe98676d17a16f078a7023635a2c9e34b2b6ea7b10d5b89321ade"
    ),
    "xs_momentum|same_close|adjusted": (
        "0be1b7086b0abc764c7638ec2d90e8c925621462d13e39be23a4a2d9a9608d69"
    ),
    "xs_momentum|same_close|raw_with_actions": (
        "fb3a51bce61bb909e123eeb66746cee9377d47d6bf499129c26c5807c9472138"
    ),
    "zscore_mr|next_open|adjusted": (
        "4ffbecd4f9c2a5c9be2f16b7f80e382cbee69fc3ec7dcb353879cb84ce113805"
    ),
    "zscore_mr|next_open|raw_with_actions": (
        "cc86ceeb29b3a495fefcdf3780012b6ca36e44e7b28ee34e827efc7c04ce1f98"
    ),
    "zscore_mr|same_close|adjusted": (
        "6fb3a060561221d01411ec81a1bff7177adc86c145e3311fa8443da6c8599491"
    ),
    "zscore_mr|same_close|raw_with_actions": (
        "0189ebe9b80846c85e395c2ee1f5a745926f1457bd943a2179dd6d7b9ae2ee12"
    ),
    "buy_and_hold|next_open|adjusted": (
        "12278c02218e3dec1ee87f8107d77daab9f9d52b67c7de090ee83f4d4425966e"
    ),
    "buy_and_hold|next_open|raw_with_actions": (
        "edcd99f9245386ed819d1488dc938d3943fa1a52c959811f23ca362216e2373a"
    ),
    "buy_and_hold|same_close|adjusted": (
        "120bc8025b8b4520a7538bbdcc0ab37c337adeb85e30386a1621d2a51b5dae64"
    ),
    "buy_and_hold|same_close|raw_with_actions": (
        "67b8ddfa1e8bed9c54ab7f21d8df7c27583128bd43799fcb4644d3c8be784a0c"
    ),
    "stack|next_open|adjusted": (
        "777a2933ee046c75b9d769faf0933d07e7b464a30d7949e75751f8efdca31e8c"
    ),
    "stack|next_open|raw_with_actions": (
        "ca76ac96d4645c1b838bf438ff8564434dcf7feb3339eb9a1e1354ca86cd21e0"
    ),
    "stack|same_close|adjusted": (
        "9d2d9a1fe9d280cbfe12ab214f85daf9a7692b49675939a9b13ddcf1d419a647"
    ),
    "stack|same_close|raw_with_actions": (
        "9bbb504997b6f447baf6be08e11149f76fa0e08e53eb727e61dd18315be87f4f"
    ),
}


def _text(value: Any) -> str:
    """Canonical text of one record; floats to six decimals."""
    if isinstance(value, Enum):
        return str(value.value)
    if isinstance(value, float):
        return f"{value:.6f}"
    if isinstance(value, str | bool | int) or value is None:
        return repr(value)
    if isinstance(value, dt.date):
        return value.isoformat()
    if isinstance(value, BaseModel):
        return _text(value.model_dump())
    if is_dataclass(value):
        return _text({f.name: getattr(value, f.name) for f in fields(value)})
    if isinstance(value, dict):
        return "{" + ",".join(f"{k}={_text(v)}" for k, v in value.items()) + "}"
    if isinstance(value, list | tuple):
        return "[" + ",".join(_text(v) for v in value) + "]"
    raise TypeError(f"no canonical text for {type(value)}")


def _digest(result: RunResult) -> str:
    sections = {
        "fills": result.fills,
        "orders": result.orders,
        "equity": result.equity,
        "actions": result.actions,
        "ledger": list(result.ledger.entries),
    }
    text = "".join(
        f"# {name}\n" + "".join(f"{_text(row)}\n" for row in rows)
        for name, rows in sections.items()
    )
    return hashlib.sha256(text.encode()).hexdigest()


def _request(case: str, timing: FillTiming, basis: PriceBasis) -> EngineRequest:
    bars, actions, days = synthetic_market()
    panel = MarketPanel.from_frames(bars, actions, days)
    if case == STACK:
        strategy, params = _desk_like(), StackParams()
    else:
        strategy = get_strategy(case)
        params = parse_params(strategy, ACTIVE_PARAMS.get(case, {}))
    return EngineRequest(
        panel=panel,
        strategy=strategy,
        params=params,
        execution=ExecutionConfig(impact_k=0.3, allow_short=True, fill_timing=timing),
        price_basis=basis,
        initial_capital_cents=10_000_000,
        start_index=min(strategy.warmup_sessions(params), len(panel) // 4),
    )


@pytest.mark.parametrize("basis", list(PriceBasis))
@pytest.mark.parametrize("timing", list(FillTiming))
@pytest.mark.parametrize("case", CASES)
def test_reference_results_are_unchanged(case: str, timing: FillTiming, basis: PriceBasis) -> None:
    result = ReferenceEngine().run(_request(case, timing, basis))
    assert result.fills, "a case without fills proves nothing"
    assert _digest(result) == DIGESTS[f"{case}|{timing.value}|{basis.value}"]


def test_sizing_on_a_view_of_the_books_equals_sizing_on_the_books() -> None:
    stepper = Stepper(_request(STACK, FillTiming.NEXT_OPEN, PriceBasis.ADJUSTED))
    stepper.begin()
    compared = 0
    for i in range(stepper.req.start_index, stepper.end + 1):
        if stepper.pending:
            view = AccountView(stepper.portfolio.cash, stepper.portfolio.holdings())
            # sizing books nothing (a repeated skip or warning does not matter here)
            stepper.start_session(i)
            ours = stepper.size_trades(stepper.pending, i, "open")
            assert stepper.size_trades(stepper.pending, i, "open", view) == ours
            compared += len(ours.sells) + len(ours.buys)
        stepper.advance(i)
    assert compared >= 20
