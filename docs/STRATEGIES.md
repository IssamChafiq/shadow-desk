# Strategy library

The rationale, rules, parameters, references and known failure modes of each strategy.
How targets become trades, and what each run assumes, is in `docs/EXECUTION.md`.

Every strategy:

- reads data only through a point-in-time `DataView`;
- returns a `TargetPortfolio` with a reason for every non-zero weight;
- is registered with `@register_strategy`, which also enforces a 100-250 word rationale;
- is covered by the truncation-invariance suite (`tests/lookahead/`), which runs automatically on every registered strategy, on both price bases.

## `sma_cross` — SMA crossover (trend)

**Rule.** For each symbol, compute the simple moving averages of the last `fast` and `slow` point-in-time adjusted closes. The symbol is in signal when SMA(fast) > SMA(slow). Symbols in signal share the capital equally; the rest are flat. Decisions are made after every close.

**Parameters.**

| Parameter | Default | Bounds |
| --- | --- | --- |
| `fast` | 50 | 2-250, must be below `slow` |
| `slow` | 200 | 3-500 |

The warm-up is `slow` sessions.

**Why it might work.** Trends persist because information spreads slowly, investors herd and institutions rebalance over weeks. Stepping aside when the fast average falls below the slow one avoids part of long bear markets.

**Known failure modes.**

- It lags in V-shaped recoveries: it enters late and exits late.
- Sideways markets cause whipsaws, and every crossing pays costs.
- Equal weighting means each entry or exit resizes every other position. Small resizes are absorbed by the 2 % band; when cash is short they are skipped.

**Reason strings.** For example "SMA(50) 412.31 > SMA(200) 398.10: long 20.0% (1 of 5 in signal)", or "insufficient history: 120/200 sessions, flat". Diagnostics: `sma_fast`, `sma_slow`, `close`.

**References.**

- Brock, Lakonishok & LeBaron (1992), "Simple Technical Trading Rules and the Stochastic Properties of Stock Returns".
- Faber (2007), "A Quantitative Approach to Tactical Asset Allocation".

**First real run (2026-12-19, `core_etf_us`, 2007-2026, adjusted, default costs):**

- CAGR 5.5 %, Sharpe 0.53, max drawdown -25.8 %, beta 0.29, 1,439 trades;
- buy-and-hold SPY over the same period: CAGR 10.5 %, Sharpe 0.61.

This is one trial, not evidence of an edge.

## `buy_and_hold` — Buy and hold (allocation, benchmark)

**Rule.** At the first decision, invest equally in every symbol that has a price, then never trade (`keep`). Symbols without a price on that day are never bought, so later listings cannot leak in.

**Parameters.** None. The warm-up is 0.

**Role.** It is the mandatory comparison for every run. The run's benchmark (SPY by default) is this strategy, run through the same engine, costs and price basis. On `raw_with_actions` its dividends accumulate as cash and are not reinvested.

**Reference.** Sharpe (1991), "The Arithmetic of Active Management".
