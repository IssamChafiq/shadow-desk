"""Overlays on hand-built series: every number below is computed by hand or by a formula."""

from __future__ import annotations

import datetime as dt
import math
from typing import Any

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from _support.panels import bars_frame
from _support.strategies import ScriptedStrategy, no_params
from shadowdesk.core.dataview import MarketPanel
from shadowdesk.core.types import TargetPortfolio
from shadowdesk.data.calendars import sessions_in_range
from shadowdesk.strategies.overlays.ensemble import portfolio_vol
from shadowdesk.strategies.overlays.sdk import (
    CombineOverlay,
    InvalidOverlayParamsError,
    OverlayContext,
    SleeveInfo,
    SleeveOverlay,
    UnknownOverlayError,
    get_overlay,
    list_overlays,
    parse_overlay_params,
)
from shadowdesk.strategies.overlays.stack import (
    OverlaySetup,
    SleeveSetup,
    StackedStrategy,
    StackError,
    StackParams,
)
from shadowdesk.strategies.sdk import StrategyState

START = dt.date(2024, 1, 2)
TREND = SleeveInfo(label="ts_momentum", strategy="ts_momentum", family="trend")
RANGE = SleeveInfo(label="rsi2_mr", strategy="rsi2_mr", family="mean_reversion")
ALLOC = SleeveInfo(label="risk_parity", strategy="risk_parity", family="allocation")


def panel(closes: dict[str, list[float]]) -> MarketPanel:
    n = len(next(iter(closes.values())))
    days = sessions_in_range("XNYS", START, START + dt.timedelta(days=3 * n + 10))[:n]
    frames = {s: bars_frame(days, list(v), list(v)) for s, v in closes.items()}
    return MarketPanel.from_frames(frames, {}, days)


def path(returns: list[float], first: float = 100.0) -> list[float]:
    return list(first * np.cumprod([1.0, *(1.0 + r for r in returns)]))


def setup(overlay_id: str, **params: Any) -> tuple[Any, Any, StrategyState]:
    overlay = get_overlay(overlay_id)
    parsed = parse_overlay_params(overlay, params)
    return overlay, parsed, overlay.init_state(parsed)


def target(day: dt.date, weights: dict[str, float]) -> TargetPortfolio:
    return TargetPortfolio(day, weights, {s: f"rule {w:+.2f}" for s, w in weights.items()})


# ------------------------------------------------------------------ registry


def test_the_six_overlays_are_registered_in_stage_order() -> None:
    metas = list_overlays()
    assert [m.id for m in metas] == [
        "regime_gate",
        "stops",
        "ensemble",
        "drawdown_brake",
        "position_caps",
        "vol_target",
    ]
    assert [m.stage for m in metas] == ["sleeve"] * 2 + ["combine"] + ["portfolio"] * 3
    assert {m.id for m in metas if m.path_dependent} == {"stops", "drawdown_brake"}


def test_unknown_overlay_and_bad_params() -> None:
    with pytest.raises(UnknownOverlayError):
        get_overlay("nope")
    with pytest.raises(InvalidOverlayParamsError, match="max_weight"):
        parse_overlay_params(get_overlay("position_caps"), {"max_weight": 3})


# ------------------------------------------------------------------ position caps


def test_position_caps_per_symbol_then_per_class() -> None:
    p = panel({"FAKEA": [100.0] * 3})
    overlay, params, state = setup(
        "position_caps",
        max_weight=0.3,
        class_caps={"commodity": 0.4},
        asset_classes={"FAKEG": "commodity", "FAKES": "commodity"},
    )
    ctx = OverlayContext()
    day = p.sessions[-1]
    out = overlay.apply(
        p.view(2),
        target(day, {"FAKEA": 0.5, "FAKEB": -0.2, "FAKEG": 0.35, "FAKES": 0.25}),
        state,
        params,
        ctx,
    )
    # FAKEA cut to 30 %; commodities 0.30 + 0.25 = 0.55 > 0.40: x 0.40 / 0.55.
    f = 0.4 / 0.55
    assert dict(out.weights) == pytest.approx(
        {"FAKEA": 0.3, "FAKEB": -0.2, "FAKEG": 0.3 * f, "FAKES": 0.25 * f}
    )
    assert out.reasons["FAKEA"] == "rule +0.50 | capped at 30% per symbol (wanted 50.0%)"
    assert out.reasons["FAKEG"].endswith(
        "capped at 30% per symbol (wanted 35.0%); commodity capped at 40% gross (was 55.0%): x 0.73"
    )
    assert out.reasons["FAKEB"] == "rule -0.20"
    assert ctx.trace["position_caps.capped"] == 3.0


# ------------------------------------------------------------------ drawdown brake


def test_drawdown_brake_on_the_target_implied_nav() -> None:
    closes = [100.0, 100.0, 80.0, 85.0, 120.0]
    p = panel({"FAKEA": closes})
    overlay, params, state = setup("drawdown_brake", threshold=0.15, recover_below=0.05)
    out = []
    for i in range(len(closes)):
        ctx = OverlayContext()
        out.append(
            (
                overlay.apply(p.view(i), target(p.sessions[i], {"FAKEA": 1.0}), state, params, ctx),
                dict(ctx.trace),
            )
        )
    assert out[1][0].weights["FAKEA"] == 1.0
    # Day 2: NAV 0.80, 20 % below the peak > 15 %: brake on, half exposure.
    assert out[2][1]["drawdown_brake.drawdown"] == pytest.approx(0.2)
    assert out[2][0].weights["FAKEA"] == 0.5
    assert (
        out[2][0]
        .reasons["FAKEA"]
        .endswith("drawdown brake: target-implied NAV 20.0% below its peak -> x 0.5")
    )
    # Day 3: the NAV earned only half the +6.25 %: 0.8 x 1.03125 = 0.825, still braking.
    assert out[3][1]["drawdown_brake.drawdown"] == pytest.approx(0.175)
    assert out[3][0].weights["FAKEA"] == 0.5
    # Day 4: +41.18 % at half: 0.825 x 1.20588 = 0.99485, within 5 % of the peak: off.
    assert out[4][1]["drawdown_brake.drawdown"] == pytest.approx(1 - 0.825 * (1 + 0.5 * 35 / 85))
    assert out[4][1]["drawdown_brake.on"] == 0.0
    assert out[4][0].weights["FAKEA"] == 1.0


# ------------------------------------------------------------------ vol target


def test_vol_target_scales_to_the_ex_ante_volatility() -> None:
    returns = [0.01, -0.01] * 20
    p = panel({"FAKEA": path(returns), "FAKEB": path([2 * r for r in returns])})
    overlay, params, state = setup("vol_target", target_vol=0.10, max_leverage=2.0)
    view = p.view(len(p) - 1)
    weights = {"FAKEA": 0.5, "FAKEB": 0.25}
    vol = portfolio_vol(view, weights, 126, 0.94)
    # The two books move together: the vol of 0.5 A + 0.25 B is that of 1.0 A,
    # an EWMA std of 1 % a day, x sqrt(252).
    assert vol == pytest.approx(portfolio_vol(view, {"FAKEA": 1.0}, 126, 0.94))
    assert vol == pytest.approx(0.01 * math.sqrt(252), rel=0.02)
    ctx = OverlayContext()
    out = overlay.apply(view, target(view.as_of, weights), state, params, ctx)
    scale = min(0.10 / vol, 2.0 / 0.75)
    assert ctx.trace["vol_target.scale"] == pytest.approx(scale)
    assert dict(out.weights) == pytest.approx({s: w * scale for s, w in weights.items()})
    assert "vol target: ex-ante 15.9% (EWMA) -> x 0.63 (target 10%, cap 2x)" in out.reasons["FAKEA"]


def test_vol_target_levers_up_to_the_cap_and_clips() -> None:
    returns = [0.001, -0.001] * 20  # 1.6 % a year: target / vol = 6.3, capped at 2 / gross
    p = panel({"FAKEA": path(returns), "FAKEB": path(returns)})
    overlay, params, state = setup("vol_target", target_vol=0.10, max_leverage=2.0)
    view = p.view(len(p) - 1)
    out = overlay.apply(
        view, target(view.as_of, {"FAKEA": 0.8, "FAKEB": 0.2}), state, params, OverlayContext()
    )
    # Scale 2.0: 1.6 is clipped to 100 %, 0.4 stays.
    assert dict(out.weights) == pytest.approx({"FAKEA": 1.0, "FAKEB": 0.4})
    assert out.reasons["FAKEA"].endswith(", clipped to 100%")


def test_vol_target_without_history_leaves_the_book_alone() -> None:
    p = panel({"FAKEA": path([0.01] * 5)})
    overlay, params, state = setup("vol_target")
    ctx = OverlayContext()
    out = overlay.apply(p.view(5), target(p.sessions[5], {"FAKEA": 0.6}), state, params, ctx)
    assert dict(out.weights) == {"FAKEA": 0.6}
    assert out.reasons["FAKEA"] == "rule +0.60 | vol target: volatility unknown, unscaled"
    assert ctx.trace["vol_target.scale"] == 1.0


def test_vol_target_garch_refits_monthly() -> None:
    rng = np.random.default_rng(5)
    returns = list(rng.normal(0, 0.01, 320) * np.repeat([1.0, 2.5, 1.0, 2.0], 80))
    p = panel({"FAKEA": path(returns)})
    overlay, params, state = setup("vol_target", estimator="garch", garch_min_obs=252)
    ctx = OverlayContext()
    last = len(p) - 1
    out = overlay.apply(p.view(last), target(p.sessions[last], {"FAKEA": 1.0}), state, params, ctx)
    assert state.values["fitted"] == (p.sessions[last].year, p.sessions[last].month)
    omega, alpha, beta = state.values["garch"]
    assert omega > 0 and alpha >= 0 and 0 < alpha + beta < 1
    assert "(GARCH)" in out.reasons["FAKEA"]
    assert 0.05 < ctx.trace["vol_target.ex_ante"] < 1.0


# ------------------------------------------------------------------ ensemble


def _combine(method: str, sleeves: list[tuple[SleeveInfo, TargetPortfolio]], p: MarketPanel):
    overlay, params, state = setup("ensemble", method=method)
    ctx = OverlayContext()
    out = overlay.combine(p.view(len(p) - 1), sleeves, state, params, ctx)
    return out, ctx.trace


def test_ensemble_equal_weight_and_attribution() -> None:
    p = panel({"FAKEA": [100.0] * 3, "FAKEB": [100.0] * 3})
    day = p.sessions[-1]
    out, trace = _combine(
        "equal_weight",
        [(TREND, target(day, {"FAKEA": 0.6})), (RANGE, target(day, {"FAKEA": 0.2, "FAKEB": 0.4}))],
        p,
    )
    assert dict(out.weights) == pytest.approx({"FAKEA": 0.4, "FAKEB": 0.2})
    assert out.reasons["FAKEA"] == (
        "ensemble equal_weight: +40.0% <- [ts_momentum +60.0% x 0.50] rule +0.60 || "
        "[rsi2_mr +20.0% x 0.50] rule +0.20"
    )
    assert out.diagnostics["FAKEA"]["sleeve.ts_momentum.weight"] == 0.6
    assert trace["sleeve.rsi2_mr.gross"] == pytest.approx(0.3)


def test_ensemble_equal_risk_scales_by_inverse_volatility() -> None:
    returns = [0.01, -0.01] * 20
    p = panel({"FAKEA": path(returns), "FAKEB": path([2 * r for r in returns])})
    day = p.sessions[-1]
    out, trace = _combine(
        "equal_risk",
        [(TREND, target(day, {"FAKEA": 1.0})), (RANGE, target(day, {"FAKEB": 1.0}))],
        p,
    )
    # B is twice as volatile: scalars 2/3 and 1/3.
    assert trace["ensemble.ts_momentum.scalar"] == pytest.approx(2 / 3)
    assert trace["ensemble.rsi2_mr.scalar"] == pytest.approx(1 / 3)
    assert dict(out.weights) == pytest.approx({"FAKEA": 2 / 3, "FAKEB": 1 / 3})


def test_ensemble_equal_risk_leaves_the_share_of_flat_sleeves_in_cash() -> None:
    returns = [0.01, -0.01] * 20
    p = panel({"FAKEA": path(returns)})
    day = p.sessions[-1]
    out, trace = _combine(
        "equal_risk", [(TREND, target(day, {"FAKEA": 1.0})), (RANGE, target(day, {}))], p
    )
    assert dict(out.weights) == pytest.approx({"FAKEA": 0.5})
    assert trace["ensemble.rsi2_mr.scalar"] == 0.0


def test_ensemble_agreement_shrinks_disputed_symbols() -> None:
    p = panel({"FAKEA": [100.0] * 3})
    day = p.sessions[-1]
    sleeves = [
        (TREND, target(day, {"FAKEA": 0.6})),
        (RANGE, target(day, {"FAKEA": -0.2})),
        (ALLOC, target(day, {"FAKEA": 0.5})),
    ]
    out, _ = _combine("agreement", sleeves, p)
    # Mean 0.3; signs +, -, +: |1| / 3 agree net -> x 1/3.
    assert out.weights["FAKEA"] == pytest.approx(0.3 / 3)
    assert out.reasons["FAKEA"].startswith(
        "ensemble agreement: +10.0% (sleeves disagree: x 0.33) <- "
    )


# ------------------------------------------------------------------ regime gate


def test_regime_gate_switches_sleeves_by_the_symbols_adx() -> None:
    trend = path([0.01] * 60)
    chop = path([0.01, -0.01] * 30)
    p = panel({"FAKET": trend, "FAKEC": chop})
    overlay, params, _ = setup("regime_gate", adx_window=5)
    view = p.view(len(p) - 1)
    day = view.as_of
    book = {"FAKET": 0.5, "FAKEC": 0.5}

    ctx = OverlayContext(sleeve=TREND)
    out = overlay.apply(view, target(day, book), overlay.init_state(params), params, ctx)
    assert dict(out.weights) == {"FAKET": 0.5}
    assert out.diagnostics["FAKET"]["adx"] == pytest.approx(100.0)
    assert out.reasons["FAKEC"].startswith("rule +0.50 | regime gate: ADX ")
    assert out.reasons["FAKEC"].endswith(", ranging: trend sleeve off")
    assert ctx.trace["regime.ts_momentum.on"] == 0.5

    ctx = OverlayContext(sleeve=RANGE)
    out = overlay.apply(view, target(day, book), overlay.init_state(params), params, ctx)
    assert dict(out.weights) == {"FAKEC": 0.5}

    ctx = OverlayContext(sleeve=ALLOC)  # allocation sleeves are never gated
    out = overlay.apply(view, target(day, book), overlay.init_state(params), params, ctx)
    assert dict(out.weights) == book


def test_regime_gate_is_undecided_without_history_and_keeps_its_regime() -> None:
    p = panel({"FAKET": path([0.01] * 60)})
    overlay, params, state = setup("regime_gate", adx_window=5)
    ctx = OverlayContext(sleeve=TREND)
    out = overlay.apply(p.view(3), target(p.sessions[3], {"FAKET": 1.0}), state, params, ctx)
    assert out.weights == {}
    assert out.reasons["FAKET"].endswith("ADX undefined, undecided: trend sleeve off")
    out = overlay.apply(p.view(60), target(p.sessions[60], {"FAKET": 1.0}), state, params, ctx)
    assert state.values["regime"] == {"FAKET": "trending"}
    assert dict(out.weights) == {"FAKET": 1.0}


# ------------------------------------------------------------------ stops


def test_trailing_stop_fires_and_re_arms() -> None:
    closes = [100.0] * 30 + [110.0, 120.0, 80.0, 80.0, 80.0, 80.0]
    p = panel({"FAKEA": closes})
    overlay, params, state = setup("stops", atr_window=5, atr_mult=3.0)
    wanted = {i: 1.0 for i in range(29, 36)} | {34: 0.0}
    out: dict[int, TargetPortfolio] = {}
    for i in range(29, 36):
        ctx = OverlayContext(sleeve=TREND)
        book = {"FAKEA": wanted[i]} if wanted[i] else {}
        out[i] = overlay.apply(p.view(i), target(p.sessions[i], book), state, params, ctx)
    assert out[31].weights == {"FAKEA": 1.0}
    assert out[31].diagnostics["FAKEA"]["stop"] < 120
    # Day 32: 80 is below 120 - 3 ATR (ATR 12.4 after the gap): stopped, still flat on day 33.
    assert out[32].weights == {} and out[33].weights == {}
    assert out[32].reasons["FAKEA"].startswith("rule +1.00 | trailing stop: close 80.00 through ")
    assert out[33].reasons["FAKEA"].endswith(f"(since {p.sessions[29]}): flat")
    # Day 34 the sleeve exits; day 35 it re-enters: a fresh entry, not stopped.
    assert out[35].weights == {"FAKEA": 1.0}


def test_time_stop() -> None:
    p = panel({"FAKEA": [100.0] * 40})
    overlay, params, state = setup("stops", atr_window=5, max_holding=3)
    weights = []
    for i in range(30, 36):
        ctx = OverlayContext(sleeve=TREND)
        t = overlay.apply(p.view(i), target(p.sessions[i], {"FAKEA": 1.0}), state, params, ctx)
        weights.append(dict(t.weights))
    assert weights == [{"FAKEA": 1.0}] * 3 + [{}] * 3
    assert ctx.trace["stops.ts_momentum.stopped"] == 1.0


# ------------------------------------------------------------------ stacked strategy


def _sleeve(label: str, schedule: dict[dt.date, dict[str, float]], symbols: tuple[str, ...]):
    return SleeveSetup(
        SleeveInfo(label=label, strategy="scripted", family="allocation"),
        ScriptedStrategy(schedule),
        no_params(),
        symbols,
    )


def _overlay(overlay_id: str, **params: Any) -> OverlaySetup:
    overlay = get_overlay(overlay_id)
    return OverlaySetup(overlay, parse_overlay_params(overlay, params))


def test_stack_carries_kept_targets_and_inserts_an_implicit_ensemble() -> None:
    p = panel({"FAKEA": [100.0] * 4, "FAKEB": [100.0] * 4})
    d = p.sessions
    stack = StackedStrategy(
        [
            _sleeve("a", {d[0]: {"FAKEA": 1.0}}, ("FAKEA",)),
            _sleeve("b", {d[0]: {"FAKEB": 0.5}, d[2]: {}}, ("FAKEB",)),
        ],
        [_overlay("position_caps", max_weight=0.4)],
    )
    assert [o.overlay.meta.id for o in stack.overlays] == ["ensemble", "position_caps"]
    params = StackParams()
    state = stack.init_state(params)
    out = [stack.on_session_close(p.view(i), state, params) for i in range(4)]
    # Flat prices: EWMA vol 0, so equal risk falls back to 1/K each.
    assert dict(out[1].weights) == pytest.approx({"FAKEA": 0.4, "FAKEB": 0.25})
    assert out[1].reasons["FAKEA"].startswith("ensemble equal_risk: +50.0% <- [a +100.0% x 0.50]")
    assert f"(decided {d[0]})" in out[1].reasons["FAKEA"]
    assert out[1].reasons["FAKEA"].endswith("capped at 40% per symbol (wanted 50.0%)")
    assert dict(out[3].weights) == pytest.approx({"FAKEA": 0.4})
    assert out[3].trace["sleeve.b.raw_gross"] == 0.0
    assert out[3].trace["stack.gross"] == pytest.approx(0.4)
    assert all(t.rebalance for t in out)


def test_stack_sleeves_only_see_their_own_symbols() -> None:
    p = panel({"FAKEA": [100.0] * 2, "FAKEB": [100.0] * 2})
    seen: list[tuple[str, ...]] = []

    class Spy(ScriptedStrategy):
        def on_session_close(self, view, state, params):  # type: ignore[no-untyped-def]
            seen.append(view.symbols)
            return super().on_session_close(view, state, params)

    sleeve = SleeveSetup(
        SleeveInfo(label="spy", strategy="scripted", family="allocation"),
        Spy({}),
        no_params(),
        ("FAKEB",),
    )
    stack = StackedStrategy([sleeve], [])
    stack.on_session_close(p.view(1), stack.init_state(StackParams()), StackParams())
    assert seen == [("FAKEB",)]


@pytest.mark.parametrize(
    ("overlays", "message"),
    [
        (["vol_target", "regime_gate"], "overlays must run sleeve, then combine, then portfolio"),
        (["ensemble", "ensemble"], "at most one combine overlay"),
    ],
)
def test_stack_rejects_a_bad_overlay_order(overlays: list[str], message: str) -> None:
    with pytest.raises(StackError, match=message) as info:
        StackedStrategy([_sleeve("a", {}, ("FAKEA",))], [_overlay(o) for o in overlays])
    assert info.value.field == "overlays"


def test_stack_rejects_duplicate_labels() -> None:
    with pytest.raises(StackError, match="unique"):
        StackedStrategy([_sleeve("a", {}, ("FAKEA",)), _sleeve("a", {}, ("FAKEB",))], [])


# ------------------------------------------------------------------ property


@settings(max_examples=60, deadline=None)
@given(
    weights=st.dictionaries(
        st.sampled_from(["FAKEA", "FAKEB", "FAKEC"]),
        st.floats(-1.0, 1.0, allow_nan=False).filter(lambda w: abs(w) > 1e-6),
        min_size=1,
    ),
    vol_scale=st.floats(0.0005, 0.05),
    target_vol=st.floats(0.02, 0.5),
    max_leverage=st.floats(1.0, 2.0),
    max_weight=st.floats(0.05, 1.0),
)
def test_vol_target_then_caps_stay_within_every_cap(
    weights: dict[str, float],
    vol_scale: float,
    target_vol: float,
    max_leverage: float,
    max_weight: float,
) -> None:
    returns = [vol_scale, -vol_scale] * 15
    p = panel(
        {s: path([r * (1 + i) for r in returns]) for i, s in enumerate(["FAKEA", "FAKEB", "FAKEC"])}
    )
    view = p.view(len(p) - 1)
    vt, vt_params, vt_state = setup("vol_target", target_vol=target_vol, max_leverage=max_leverage)
    caps, caps_params, caps_state = setup("position_caps", max_weight=max_weight)
    ctx = OverlayContext()
    out = vt.apply(view, target(view.as_of, weights), vt_state, vt_params, ctx)
    assert all(abs(w) <= 1.0 for w in out.weights.values())
    assert out.gross <= max(max_leverage, sum(abs(w) for w in weights.values())) + 1e-9
    out = caps.apply(view, out, caps_state, caps_params, ctx)
    assert all(abs(w) <= max_weight + 1e-12 for w in out.weights.values())
    assert out.gross <= max_leverage + 1e-9
    assert set(out.reasons) >= set(out.weights)


def test_overlay_protocols_are_satisfied() -> None:
    for meta in list_overlays():
        overlay = get_overlay(meta.id)
        kind = CombineOverlay if meta.stage == "combine" else SleeveOverlay
        assert callable(getattr(overlay, "combine" if kind is CombineOverlay else "apply"))


def test_the_desk_stack_preset_is_a_valid_stack() -> None:
    from shadowdesk.core.config import RunConfig
    from shadowdesk.strategies.presets import DESK_STACK
    from shadowdesk.strategies.sdk import get_strategy, parse_params

    config = RunConfig.model_validate(
        {
            "strategy": DESK_STACK.strategy,
            "sleeves": [s.model_dump() for s in DESK_STACK.sleeves],
            "overlays": [o.model_dump() for o in DESK_STACK.overlays],
            "start": "2010-01-04",
            "end": "2020-12-31",
        }
    )
    assert config.research_family == "stack:rsi2_mr+ts_momentum+xs_momentum+zscore_mr"
    sleeves = []
    for spec in DESK_STACK.sleeves:
        strategy = get_strategy(spec.strategy)
        info = SleeveInfo(spec.strategy, spec.strategy, strategy.meta.family)
        sleeves.append(SleeveSetup(info, strategy, parse_params(strategy, spec.params), ("SPY",)))
    stack = StackedStrategy(sleeves, [_overlay(o.id, **o.params) for o in DESK_STACK.overlays])
    assert [o.overlay.meta.id for o in stack.overlays] == [o.id for o in DESK_STACK.overlays]
