# Strategy library

The rationale, rules, parameters, references and known failure modes of each strategy.
Ten strategies, six overlays and composite runs. The strategy and overlay sections follow the metadata the code registers, so the Strategies page and this file say the same thing.
How targets become trades, and what each run assumes, is in `docs/EXECUTION.md`.

Every strategy:

- reads data only through a point-in-time `DataView`;
- returns a `TargetPortfolio` with a reason for every non-zero weight;
- is registered with `@register_strategy`, which also enforces a 100-250 word rationale;
- is covered by the truncation-invariance suite (`tests/lookahead/`), which runs automatically on every registered strategy, on both price bases, with default parameters and with parameters that make it trade on the synthetic fixture;
- has hand-computed toy tests in `tests/unit/strategies/`.

Monthly strategies rebalance on the first session of a new month, seen only through the view's own sessions (no calendar look-ahead), and return "keep" in between. Mean-reversion strategies size each position as one slot of 1/N of the universe, so a crowded day never levers up.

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

## `ts_momentum` — Time-Series Momentum (trend)

Long each asset whose 12-month excess return is positive, sized to 40 % vol per asset; monthly. Default universe `core_etf_us`; it can short.

**Rules.**

On the first session of each month, for every asset with `lookback + 1` closes and `vol_window` returns of history:

1. Excess return = close / close `lookback` sessions ago - 1 - `risk_free_rate` x lookback / 252.
2. Volatility = sample standard deviation of the last `vol_window` daily returns x sqrt(252).
3. Weight = sign(excess return) x (`target_vol` / volatility) / N, clipped to [-1, 1], where N is the number of assets with enough history. Negative signs are flat unless `long_short` is on.

Between rebalances the positions are kept. The account's gross cap (or a vol-target overlay) scales the book when the weights add up to more than it allows.

**Parameters.**

| Parameter | Default | Meaning |
| --- | --- | --- |
| `lookback` | `252` | Trend lookback in sessions (252 = 12 months) (2 to 504) |
| `vol_window` | `63` | Sessions used to estimate each asset's volatility (2 to 252) |
| `target_vol` | `0.4` | Annualised volatility each position is scaled to before the 1/N split (0 to 1.0) |
| `risk_free_rate` | `0.0` | Annual rate subtracted from the trailing return (excess return) (0 to 0.2) |
| `long_short` | `false` | Short assets in a downtrend (the run must allow shorting) |

**Why it might work.** Time-series momentum asks a simple question of each asset on its own: has it
gone up over the past year? If yes, hold it; if not, stay out (or go short when
allowed). Unlike cross-sectional momentum, it does not compare assets with each
other, so it can be out of every market at once, which is what protects it in
long bear markets.

Moskowitz, Ooi and Pedersen found this pattern in 58 futures markets, and Hurst,
Ooi and Pedersen traced it back more than a century. The usual explanations are
behavioural: investors under-react to news at first, then over-react as the
trend becomes obvious, and hedgers pay speculators to take the other side.

Each position is scaled so that it would carry about 40 % annualised volatility
on its own, then divided by the number of assets. This risk scaling stops calm
assets such as short Treasuries from being irrelevant and wild ones such as oil
from dominating. The total usually exceeds what the account can hold, so the
gross-exposure cap or a volatility-target overlay scales the whole book down
proportionally. It rebalances monthly, which keeps trading costs modest.

**Known failure modes.**

- Sharp trend reversals (2009 rebound, 2020 crash and recovery) hit it before the 12-month signal turns.
- Range-bound years with no persistent trend produce small, repeated losses.
- Scaled by recent volatility, it holds large positions in calm assets just before a volatility spike.

**References.**

- Moskowitz, T., Ooi, Y. H. & Pedersen, L. H. (2012), "Time Series Momentum".
- Hurst, B., Ooi, Y. H. & Pedersen, L. H. (2017), "A Century of Evidence on Trend-Following Investing".

## `xs_momentum` — Cross-Sectional Momentum (momentum)

Hold the top 30 % of assets by 12-1 month return, equal weight; monthly. Default universe `sectors_us`.

**Rules.**

On the first session of each month:

1. For every asset with closes `lookback` and `skip` sessions ago, compute the 12-1 return = close[t - skip] / close[t - lookback] - 1.
2. Rank them (ties by symbol). Hold the top ceil(`top_fraction` x N) at equal weight; the rest are flat.

Assets listed later join the ranking once they have `lookback` sessions.

**Parameters.**

| Parameter | Default | Meaning |
| --- | --- | --- |
| `lookback` | `252` | Ranking window start, sessions ago (252 = 12m) (3 to 504) |
| `skip` | `21` | Most recent sessions left out (21 = 1 month) (0 to 126) |
| `top_fraction` | `0.3` | Share of ranked assets held (rounded up) (0 to 1.0) |

**Why it might work.** Cross-sectional momentum ranks assets against each other: the ones that rose
most over the past year tend to keep outperforming the ones that rose least
over the next few months. Jegadeesh and Titman documented it on US stocks in
1993, and Asness, Moskowitz and Pedersen found it in every asset class they
looked at, from equity indices to currencies.

The ranking uses the "12-1" return: from twelve months ago to one month ago.
The most recent month is skipped because very short-term returns tend to
reverse (a bid-ask bounce and liquidity effect), which would otherwise pollute
the signal.

The strategy holds the top 30 % of the universe in equal weight and rebalances
monthly. It is always invested: in a falling market it holds the assets that
fall least, so it does not protect against bear markets the way time-series
momentum can. On sector ETFs it is a sector-rotation strategy; on single stocks
it is the classic momentum factor, with the survivorship bias of a universe
picked from today's large companies.

**Known failure modes.**

- Momentum crashes: sharp market rebounds (2009) reward last year's losers.
- Always invested: it falls with the market in broad bear markets.
- With few assets (11 sectors) a single ranking change moves a third of the book.

**References.**

- Jegadeesh, N. & Titman, S. (1993), "Returns to Buying Winners and Selling Losers".
- Asness, C., Moskowitz, T. & Pedersen, L. H. (2013), "Value and Momentum Everywhere".

## `dual_momentum` — Dual Momentum (allocation)

Hold the better of US and international equity if it beats T-bills over 12 months, else bonds; monthly. Default universe `dual_momentum_us`.

**Rules.**

On the first session of each month, with `lookback` sessions of history for the three momentum roles:

1. Pick the equity role (`us_equity` or `intl_equity`) with the higher trailing return.
2. If its return beats the `tbills` return, hold it at 100 %.
3. Otherwise hold `bonds` at 100 %.

Other symbols in the run are ignored.

**Parameters.**

| Parameter | Default | Meaning |
| --- | --- | --- |
| `us_equity` | `"SPY"` | US equity market (relative momentum) |
| `intl_equity` | `"EFA"` | International equity market |
| `tbills` | `"SHY"` | Cash proxy: the absolute momentum hurdle |
| `bonds` | `"IEF"` | Safe asset held when equities trend down |
| `lookback` | `252` | Momentum lookback in sessions (2 to 504) |

**Why it might work.** Dual momentum combines the two kinds of momentum in one monthly decision.
Relative momentum picks the stronger of two equity markets, US and
international, by their trailing 12-month return. Absolute momentum then asks
whether that winner beat Treasury bills over the same year. If it did, the
strategy holds it; if not, equities as a whole are in a downtrend and it moves
everything into intermediate-term bonds.

Antonacci's argument is that relative momentum alone keeps you invested in the
"least bad" market during a crash, while absolute momentum alone ignores which
market is leading. Together they aim to capture most of the equity premium
while sidestepping long bear markets such as 2008, when the absolute filter
moved to bonds.

The whole portfolio sits in one asset at a time, so the result depends heavily
on a few monthly switches. Here the Treasury-bill hurdle is SHY (1-3 year
Treasuries), the closest proxy in the free daily data; true bills would set a
slightly lower bar. The four roles are parameters, so other markets can be
tested, but changing them is a new research family.

**Known failure modes.**

- Fast crashes (2020): the 12-month signal switches after most of the damage.
- Whipsaw near the hurdle: switching back and forth at the start of each month.
- Bonds and stocks falling together (2022) leave no safe asset.
- Fully concentrated in one asset, so outcomes hinge on a few switches.

**References.**

- Antonacci, G. (2014), "Dual Momentum Investing: An Innovative Strategy for Higher Returns with Lower Risk".

## `risk_parity` — Risk Parity (Inverse Volatility) (allocation)

Weights inversely proportional to 63-session volatility, fully invested; monthly. Default universe `risk_parity_us`.

**Rules.**

On the first session of each month, for every asset with `vol_window` daily returns of history: volatility = sample standard deviation of those returns. Weight = (1 / volatility) / sum over assets of (1 / volatility). Weights sum to 100 %. Correlations are ignored.

**Parameters.**

| Parameter | Default | Meaning |
| --- | --- | --- |
| `vol_window` | `63` | Sessions used to estimate each asset's volatility (2 to 504) |

**Why it might work.** A classic 60/40 portfolio looks balanced in dollars but not in risk: stocks are
three to four times as volatile as bonds, so they drive almost all of its ups
and downs. Risk parity balances risk instead. Each asset gets a weight
inversely proportional to its recent volatility, so a calm bond fund gets a
large weight and a volatile commodity fund a small one, and each contributes
roughly the same amount of day-to-day risk.

Asness, Frazzini and Pedersen argue that this works because many investors
cannot or will not use leverage: to reach higher returns they overweight risky
assets, which bids those up and leaves safe assets offering more return per
unit of risk. Holding more of the safe assets harvests that premium.

This version is the simple baseline a portfolio manager would start from:
inverse 63-session volatility, ignoring correlations, fully invested without
leverage, rebalanced monthly. It is not a forecast of returns, only a rule for
spreading risk, which makes it a useful reference point for the other
strategies. Without leverage its returns are modest; with a volatility-target
overlay it can be scaled up.

**Known failure modes.**

- Rising rates hurt the large bond weight (2022).
- Correlations jump towards one in crises, so the risk is less spread than it looks.
- Unlevered, its return is low: most of the capital sits in bonds.

**References.**

- Asness, C., Frazzini, A. & Pedersen, L. H. (2012), "Leverage Aversion and Risk Parity".

## `zscore_mr` — Z-Score Mean Reversion (mean reversion)

Long when z(20) < -2; exit at z > 0, after 10 sessions or at a 3 ATR stop. Default universe `core_etf_us`; it can short.

**Rules.**

After every close, for each symbol: z = (close - SMA(`window`)) / std(`window`) (population std).

- **Flat:** enter long when z < -`entry_z` (short when z > +`entry_z` if `short` is on). The stop is set at entry close - `atr_mult` x ATR(`atr_window`) (mirrored for shorts).
- **Long:** exit when z > `exit_z`, when the close falls to the stop, or after `max_holding` sessions. No re-entry on the exit session.

Each position is one slot of 1/N of equity. Stops are checked on closes and filled at the next open.

**Parameters.**

| Parameter | Default | Meaning |
| --- | --- | --- |
| `window` | `20` | Mean and std window (sessions) (3 to 250) |
| `entry_z` | `2.0` | Enter when \|z\| exceeds this (0 to 5) |
| `exit_z` | `0.0` | Exit a long when z rises above this (mirrored) (-2 to 2) |
| `max_holding` | `10` | Time stop (sessions) (1 to 250) |
| `atr_window` | `14` | ATR window (sessions) (2 to 100) |
| `atr_mult` | `3.0` | Stop distance from the entry, in ATRs (0 to 20) |
| `short` | `false` | Also short at z above +entry_z (the run must allow shorting) |

**Why it might work.** Over a few days, prices often overshoot: a large seller, a headline or a margin
call pushes an asset further than its news justifies, and the price drifts back
once the pressure is gone. The z-score measures that stretch: how many
standard deviations today's close sits from its 20-session average. A z-score
of -2 means the price is unusually far below its recent mean.

The strategy buys at z below -2 and sells once the price is back at or above
its average (z above 0). Two exits protect it when the overshoot is not
temporary. A time stop closes the trade after 10 sessions ("dead money": the
expected bounce did not come). A protective stop three average true ranges
below the entry price closes it if the fall keeps going, which is how a
genuine repricing looks.

The rules run on free daily data, with holding periods of days. Each position
takes a fixed slot of 1/N of the account, so a new entry never resizes the
others. The short side mirrors the rules and is off unless enabled.

**Known failure modes.**

- Strong trends: a falling asset keeps making new lows and hits the stop.
- Regime changes (a crash) look like an opportunity at z = -2.
- Many small wins and a few large losses: the win rate flatters it.

**References.**

- Chan, E. (2013), "Algorithmic Trading: Winning Strategies and Their Rationale".

## `rsi2_mr` — RSI(2) Pullback (mean reversion)

Long when RSI(2) < 10 and close > SMA(200); exit at RSI(2) > 50 or 5 sessions. Default universe `sectors_us`.

**Rules.**

After every close, for each symbol (RSI is Wilder's, computed over the last 10 x `rsi_window` + 1 closes):

- **Flat:** enter long when RSI(`rsi_window`) < `entry_below` and close > SMA(`trend_window`).
- **Long:** exit when RSI > `exit_above` or after `max_holding` sessions. No re-entry on the exit session.

Each position is one slot of 1/N of equity. Long only.

**Parameters.**

| Parameter | Default | Meaning |
| --- | --- | --- |
| `rsi_window` | `2` | RSI window (sessions) (2 to 30) |
| `entry_below` | `10.0` | Enter when RSI is below (0 to 50) |
| `exit_above` | `50.0` | Exit when RSI is above (0 to 100) |
| `trend_window` | `200` | Only buy above this moving average (sessions) (2 to 400) |
| `max_holding` | `5` | Time stop (sessions) (1 to 100) |

**Why it might work.** A two-session RSI is an extremely short-term gauge of selling pressure: below
10, the last couple of sessions were almost all down moves. Connors and
Alvarez observed that in liquid equity indices and ETFs such sharp, short
pullbacks tend to be followed by a bounce within days, as liquidity providers
who absorbed the selling unwind and dip buyers step in.

The 200-session moving average filter is the crucial part. The strategy only
buys pullbacks when the long-term trend is up (close above SMA(200)), because
a two-day drop inside a bear market is far more likely to be the start of a
larger decline. It sells into strength once RSI(2) rises above 50, or after
five sessions if the bounce never comes.

Trades are short and frequent, so costs matter: a few basis points of
slippage per trade add up quickly, and the edge documented on older data has
shrunk as the pattern became well known. On sector ETFs each position takes a
fixed slot of 1/N of the account. There is no price stop, by design of the
original rules; the trend filter and the time stop are the risk controls.

**Known failure modes.**

- Sharp breaks of the uptrend: the first leg down looks like a pullback.
- Costs: many short trades, each paying commission and slippage.
- Crowding: the pattern is widely known, and its edge has decayed.

**References.**

- Connors, L. & Alvarez, C. (2009), "Short Term Trading Strategies That Work".

## `bollinger_mr` — Bollinger Reversion (ranging regime) (mean reversion)

Long below the lower band (20, 2 sigma) when ADX(14) < 20; exit at the middle. Default universe `core_etf_us`.

**Rules.**

After every close, for each symbol (ADX is Wilder's, computed over the last 10 x `adx_window` sessions):

- **Flat:** enter long when close < lower band (SMA(`window`) - `k` x population std) and ADX(`adx_window`) < `adx_max`.
- **Long:** exit when close >= the middle band (SMA(`window`)), or after `max_holding` sessions if set. No re-entry on the exit session.

Each position is one slot of 1/N of equity. Long only.

**Parameters.**

| Parameter | Default | Meaning |
| --- | --- | --- |
| `window` | `20` | Band window (sessions) (3 to 250) |
| `k` | `2.0` | Band width in standard deviations (0 to 5) |
| `adx_window` | `14` | ADX window (sessions) (2 to 100) |
| `adx_max` | `20.0` | Only enter when ADX is below (ranging market) (0 to 100) |
| `max_holding` | `null` | Optional time stop (sessions); empty = off |

**Why it might work.** Bollinger bands surround a 20-session moving average at two standard deviations
on each side. In a market that moves sideways, a close below the lower band is
an unusually stretched move that tends to snap back towards the average, the
middle band. In a trending market the same signal is a trap: prices can "walk
the band" for weeks.

That is why this strategy only trades when the Average Directional Index is
below 20, the conventional threshold for a ranging, trendless market. A
rising ADX signals a strengthening trend, which is exactly when mean reversion
fails.

The exit is the middle band: once the price is back at its average, the
stretch has gone and so has the reason for the trade. Each position takes a
fixed slot of 1/N of the account. An optional time stop limits how long a
position may wait for the reversion; it is off by default, as in the
classic rule.

**Known failure modes.**

- A range that breaks into a trend: ADX lags, so the first entries of a selloff pass.
- Low-volatility drifts: the bands narrow and small moves trigger entries.
- Without a stop, one position can stay open through a long decline.

**References.**

- Bollinger, J. (2001), "Bollinger on Bollinger Bands".
- Wilder, J. W. (1978), "New Concepts in Technical Trading Systems".

## `pairs_coint` — Cointegrated Pairs (statistical arbitrage)

Trade the spread of pairs that pass a rolling cointegration screen: in at |z| > 2, out at 0.5, stop at 4 or when the link breaks. Default universe `pairs_candidates`; it can short.

**Rules.**

After every close, for each pair (y, x) on the last `formation` log adjusted closes:

1. **Screen:** Engle-Granger test (OLS of log y on log x, then an ADF with `adf_lags` lags on the residuals; MacKinnon p-value) and the AR(1) half-life of the residual spread. The pair passes when p < `pvalue_max` and the half-life is within [`half_life_min`, `half_life_max`].
2. **z-score:** latest residual / its standard deviation (OLS), or the Kalman forecast error / the standard deviation of the window's earlier errors.
3. **Flat and passing:** z < -`entry_z` buys the spread (long y, short x); z > `entry_z` sells it.
4. **Open:** close when |z| < `exit_z`; cut when |z| > `stop_z` or the p-value rises above `break_pvalue`.

Each pair gets 1/(number of pairs) of gross exposure, half per leg, dollar-neutral. The hedge ratio drives the signal, not the sizing. Requires shorting.

**Parameters.**

| Parameter | Default | Meaning |
| --- | --- | --- |
| `pairs` | `[]` | Pairs (y, x) to trade; empty = the candidate pairs of the run's universe |
| `formation` | `252` | Rolling window of the cointegration screen (40 to 1000) |
| `pvalue_max` | `0.05` | Trade only when the Engle-Granger p-value is below (0 to 1) |
| `half_life_min` | `5.0` | Shortest half-life (1 to 250) |
| `half_life_max` | `60.0` | Longest half-life (1 to 500) |
| `hedge` | `"ols"` | Hedge ratio: rolling OLS or a 2-state Kalman filter |
| `kalman_delta` | `0.0001` | How fast the Kalman hedge ratio may drift (0 to 0.1) |
| `entry_z` | `2.0` | Open when \|z\| exceeds this (0 to 10) |
| `exit_z` | `0.5` | Close when \|z\| falls below (0 to 10) |
| `stop_z` | `4.0` | Cut when \|z\| exceeds this (0 to 20) |
| `break_pvalue` | `0.2` | Cut when the rolling p-value rises above (broken) (0 to 1) |
| `adf_lags` | `1` | Lagged differences in the ADF (0 to 10) |

**Why it might work.** Two prices are cointegrated when each wanders like a random walk, yet the
spread between them keeps returning to its average: two soft-drink makers
selling to the same customers, or gold and the miners that dig it. When the
spread stretches far from normal, the strategy buys the cheap leg and sells
the rich one, betting that the economic link pulls them back together.

Correlation is not enough: two prices can move together day to day and still
drift apart for years. The Engle-Granger test asks the right question, whether
the spread is stationary. Every session it re-runs on the last 252 sessions; a
pair trades only if the test's p-value is below 0.05 and the spread's
half-life, the time a deviation takes to shrink by half, is between 5 and 60
sessions, fast enough to trade and slow enough to be more than noise.

The hedge ratio comes from a rolling regression or a Kalman filter. Trades
open at a z-score beyond 2 and close near 0.5. They are cut at 4, or as soon
as the rolling p-value rises above 0.2: the relationship has broken, as Gatev,
Goetzmann and Rouwenhorst saw in pairs that never reconverged. Positions are
dollar-neutral, so the market's direction matters little; shorting is
required.

**Known failure modes.**

- Structural breaks: a merger, a scandal or a new regulation ends the link for good.
- Divergence is often information, not noise: the stop at |z| > 4 loses.
- The rolling screen is a search over pairs: a p-value below 0.05 happens by chance 1 time in 20.
- Short legs pay borrow fees and dividends to the lender.

**References.**

- Gatev, E., Goetzmann, W. & Rouwenhorst, K. G. (2006), "Pairs Trading: Performance of a Relative-Value Arbitrage Rule".
- Chan, E. (2013), "Algorithmic Trading: Winning Strategies and Their Rationale".
- Engle, R. F. & Granger, C. W. J. (1987), "Co-Integration and Error Correction: Representation, Estimation, and Testing".

# Overlays and composite runs

Overlays transform target portfolios. They are pure and causal: they read data through the same point-in-time `DataView` as strategies, keep their memory in their own state, and never see the account. So a composite run gives the same targets on every engine and in paper accounts, and the truncation suite covers overlays too (one case per overlay around a simple sleeve, plus a composite with every overlay, on both price bases).

Every overlay appends its note to the reason of each weight it changes, so the journal shows the rule that wanted a position and every overlay that changed it, in order: "RSI(2) 6.3 < 10 ... | regime gate: ... | vol target: ex-ante 7.9% (EWMA) -> x 1.27 (target 10%, cap 2x)".

## Stages and order

Overlays run in three stages, and the run config lists them in this order (the API rejects any other):

1. **sleeve** (`regime_gate`, `stops`): applied to each sleeve's target on its own, so a gate or a stop knows which strategy it is judging;
2. **combine** (`ensemble`, at most one): merges the sleeves into one book. A stack with several sleeves and no ensemble gets an implicit equal-risk ensemble;
3. **portfolio** (`drawdown_brake`, `vol_target`, `position_caps`): applied to the combined book, in the declared order. Caps last is the usual choice: then no symbol ends above its cap whatever the vol target did.

## How a stack runs

A composite run has `strategy = "stack"` and up to six `sleeves`, each a strategy with its own parameters and its own universe or symbol list. The run's symbols are the union of the sleeves'. `StackedStrategy` implements the ordinary strategy contract, so the engine sees one strategy. Each session it:

1. asks each sleeve for its target on a view restricted to the sleeve's own symbols (an "equal weight" sleeve divides by its own universe, not the union);
2. carries forward the last real target of a sleeve that answered "keep" (a monthly sleeve between rebalances), so the combination always sees each sleeve's intended weights. A stack therefore returns a full target every session; the rebalance band absorbs small drifts;
3. applies the overlays by stage and returns one target with a trace: the gross weight of each sleeve before and after the ensemble, ensemble scalars, the vol-target scale and ex-ante volatility, the share of each sleeve's symbols the regime gate switches on, stops in force and the brake state. The trace is stored with the run (`stack.parquet`) and drawn on the run's Stack tab.

A single strategy may also have overlays: it runs as a one-sleeve stack, and its research family is unchanged. A stack's research family is its set of sleeve strategies (`stack:rsi2_mr+ts_momentum+xs_momentum+zscore_mr`): changing overlays or parameters is another trial of the same family.

**Leverage.** With a `vol_target` overlay, the run's gross cap is raised to the overlay's `max_leverage` (default 2). Above 1x, the account borrows cash at the cash rate plus the margin spread (`docs/EXECUTION.md`). A gross cap above 1 without a vol target is refused: leverage must come from an explicit risk rule.

## The six overlays

### `regime_gate` — Regime gate (ADX) (stage: sleeve)

Trend sleeves on when ADX(14) > 25, mean-reversion sleeves when < 20, per symbol.

**Rules.**

For each sleeve and each of its symbols, after every close: ADX(`adx_window`) over the last 10 x `adx_window` sessions. ADX > `trend_above` sets the regime to **trending**, ADX < `range_below` to **ranging**; in between the regime is unchanged (it starts undecided). Trend and momentum sleeves keep a weight only in a trending regime, mean-reversion sleeves only in a ranging one. Allocation and stat-arb sleeves pass unchanged.

**Parameters.**

| Parameter | Default | Meaning |
| --- | --- | --- |
| `adx_window` | `14` | ADX window (sessions) (2 to 100) |
| `trend_above` | `25.0` | ADX above this: trending (trend sleeves on) (0 to 100) |
| `range_below` | `20.0` | ADX below this: ranging (mean reversion on) (0 to 100) |

**Why.** Trend rules and mean-reversion rules are bets on opposite market behaviour. A
trend follower profits when moves persist; a mean reverter profits when they
fade. Running both all the time means one of them is usually fighting the
market. The regime gate uses the Average Directional Index of each symbol to
decide which one may hold it: above 25 the symbol is trending, so trend and
momentum sleeves may hold it; below 20 it is ranging, so mean-reversion sleeves
may. Between 20 and 25 nothing changes: this hysteresis stops the gate from
flickering on and off around a single threshold. Allocation and pairs sleeves
are not gated. A rising ADX is a strengthening trend, exactly when mean
reversion fails.

**References.**

- Wilder, J. W. (1978), "New Concepts in Technical Trading Systems".

### `stops` — Trailing and time stops (stage: sleeve, path-dependent)

ATR(14) x 3 trailing stop on every entry, plus an optional time stop.

**Rules.**

For each sleeve and symbol with a non-zero weight, after every close: track the best close since the entry decision. Stop when the close falls to best - `atr_mult` x ATR(`atr_window`) (mirrored for shorts), or after `max_holding` sessions if set. A stopped symbol stays flat in that sleeve until the sleeve's own weight returns to zero or changes side.

**Parameters.**

| Parameter | Default | Meaning |
| --- | --- | --- |
| `atr_window` | `14` | ATR window (sessions) (2 to 100) |
| `atr_mult` | `3.0` | Stop distance from the best close, in ATRs (0 to 20) |
| `max_holding` | `null` | Optional time stop (sessions); empty = off |

**Why.** A strategy's own exit can come too late: a trend rule waits for its moving
averages to cross, a monthly rule waits for the end of the month. A trailing
stop caps how much of an open gain, or of the capital, one position may give
back. It trails the best close since entry by a multiple of the Average True
Range, so it sits wider on volatile assets and tighter on calm ones. A time
stop closes positions that have gone nowhere for too long. Once a stop fires,
the sleeve stays out of that symbol until its own rule exits, so the stop is
not immediately undone by the next decision. Stops are checked on closes and
filled at the next open, like every other order: on daily data a gap can
still go through the stop.


### `ensemble` — Ensemble of sleeves (stage: combine)

Combine sleeves: equal risk (default), equal weight or agreement-scaled.

**Rules.**

With K sleeves, after every close:

- **equal_weight:** each sleeve's weights x 1/K.
- **equal_risk:** sleeve k's ex-ante volatility s_k = sqrt(w_k' S w_k x 252), with S the EWMA covariance (`ewma_lambda`) of the last `vol_lookback` daily returns. Active (non-flat) sleeves get (1/s_k) / sum(1/s_j) x (active / K); a flat sleeve's share stays in cash.
- **agreement:** 1/K, then each symbol x |sum of signs| / number of sleeves holding it.

The combined weight of a symbol is the sum of the scaled sleeve weights.

**Parameters.**

| Parameter | Default | Meaning |
| --- | --- | --- |
| `method` | `"equal_risk"` | equal_risk: budget 1/vol per sleeve; equal_weight: 1/K; agreement: 1/K, scaled down where sleeves disagree |
| `vol_lookback` | `126` | Sessions of returns behind the vol estimate (21 to 756) |
| `ewma_lambda` | `0.94` | EWMA decay of the covariance (RiskMetrics) (0.5 to 1.0) |

**Why.** Diversifying across strategies is cheaper than diversifying across markets:
a trend sleeve and a short-term reversion sleeve often make money at different
times, so the combination is smoother than either. How the capital is split
matters. Equal weight gives each sleeve the same money, which lets the most
volatile sleeve dominate the risk. Equal risk gives each sleeve the same
expected volatility instead: a sleeve's budget is inversely proportional to the
ex-ante volatility of its own portfolio, estimated with an exponentially
weighted covariance of recent returns. Agreement scaling sizes a symbol down
when the sleeves disagree on it and keeps it when they agree. A sleeve that is
flat keeps its budget in cash rather than handing it to the others. Each
position keeps its attribution: the reason lists every sleeve's contribution.

**References.**

- Asness, C., Frazzini, A. & Pedersen, L. H. (2012), "Leverage Aversion and Risk Parity".

### `drawdown_brake` — Drawdown brake (stage: portfolio, path-dependent)

Halve exposure past a 15 % drawdown of the target-implied NAV; path-dependent.

**Rules.**

After every close: NAV x= 1 + sum of yesterday's final weights x today's close-to-close returns (adjusted, no costs). Drawdown = 1 - NAV / peak NAV. Start braking when it exceeds `threshold`; stop once it is below `recover_below`. While braking every weight is multiplied by `factor`.

**Parameters.**

| Parameter | Default | Meaning |
| --- | --- | --- |
| `threshold` | `0.15` | Brake when the drawdown exceeds this (0 to 1) |
| `recover_below` | `0.05` | Release when the drawdown is back under this (0 to 1) |
| `factor` | `0.5` | Exposure kept while braking (0 to 1) |

**Why.** A drawdown brake cuts risk after large losses: when the book is more than 15 %
below its peak, exposure is halved, and it is restored once the drawdown is back
under 5 %. It limits the damage of a strategy that has stopped working, at the
cost of missing part of the rebound when the losses were only bad luck. It is
path-dependent by nature, which is why it is off by default and labelled as
such. To stay independent of the engine, the drawdown is measured on the
target-implied NAV: a frictionless equity curve rebuilt from the stack's own
final weights and each session's close-to-close returns. It approximates the
account's drawdown, without costs or fill timing.


### `position_caps` — Position caps (stage: portfolio)

At most 25 % per symbol (and optional caps per asset class); excess to cash.

**Rules.**

After every close: each |weight| above `max_weight` is cut to it. Then, for each class in `class_caps`, if the gross weight of its symbols exceeds the cap, they are all scaled down pro rata to it. Symbols without a class are only subject to the symbol cap. The excess stays in cash.

**Parameters.**

| Parameter | Default | Meaning |
| --- | --- | --- |
| `max_weight` | `0.25` | Largest \|weight\| of any one symbol (0 to 1.0) |
| `class_caps` | `{}` | Largest gross weight per asset class, e.g. {"commodity": 0.2} |
| `asset_classes` | `{}` | Symbol -> asset class; filled from config/asset_classes.yaml when empty |

**Why.** Every model is wrong some of the time, and concentration turns one wrong call
into a large loss. A position cap is the simplest guard: no symbol may exceed a
fixed share of the account, 25 % by default, whatever the strategies want.
Optional caps per asset class (equity, bonds, commodities, credit, real estate)
stop several correlated symbols from adding up to one large bet. The excess is
left in cash, not handed to other positions: redistributing it would silently
change the strategy's decisions. Caps apply to absolute weights, so shorts are
capped too.


### `vol_target` — Volatility target (stage: portfolio)

Scale the book so its ex-ante volatility is 10 % a year, leverage up to 2x.

**Rules.**

After every close: ex-ante volatility s of the current weights w.

- **ewma:** s = sqrt(w' S w x 252), S the EWMA covariance (`ewma_lambda`) of the last `vol_lookback` daily returns.
- **garch:** the book's past daily returns under today's weights (all history in the panel); a GARCH(1,1) is refitted on that expanding window on the first session of each month and filtered over the last 252 sessions. EWMA is used until `garch_min_obs` returns exist or if the fit fails.

Scale = min(`target_vol` / s, `max_leverage` / gross). Every weight is multiplied by the scale and clipped to [-1, 1]. Above 1 the account borrows cash at the cash rate plus the margin spread.

**Parameters.**

| Parameter | Default | Meaning |
| --- | --- | --- |
| `target_vol` | `0.1` | Annualised volatility target (0.10 = 10 %) (0.01 to 0.5) |
| `max_leverage` | `2.0` | Cap on gross exposure after scaling (0.1 to 2.0) |
| `estimator` | `"ewma"` | EWMA covariance, or GARCH(1,1) on the book's returns |
| `vol_lookback` | `126` | Sessions of returns behind the EWMA estimate (21 to 756) |
| `ewma_lambda` | `0.94` | EWMA decay (0.5 to 1.0) |
| `garch_min_obs` | `504` | Returns needed before GARCH is fitted (252 to 5000) |

**Why.** Volatility clusters: calm weeks follow calm weeks and turbulent weeks follow
turbulent ones, while average returns change much less. Moreira and Muir showed
that taking less risk when recent volatility is high, and more when it is low,
raises risk-adjusted returns for many portfolios. This overlay estimates the
book's ex-ante volatility every session and scales every weight by the same
factor so the expected volatility matches the target, 10 % a year by default.
Above a scale of one the account borrows on margin, which costs interest, up to
the leverage cap. This is not volatility trading with options: here volatility
only sets the position size.

**References.**

- Moreira, A. & Muir, T. (2017), "Volatility-Managed Portfolios".
- Bollerslev, T. (1986), "Generalized Autoregressive Conditional Heteroskedasticity".

## The Desk Stack

The one-click preset of the Lab (`GET /presets`). It is a starting point to test, not a recommendation.

| Part | Setting |
| --- | --- |
| Sleeves | `ts_momentum` on `core_etf_us`, `xs_momentum` on `sectors_us`, `rsi2_mr` on `sectors_us`, `zscore_mr` on `core_etf_us` |
| Overlays, in order | `regime_gate` (ADX 14, > 25 trend, < 20 range) -> `ensemble` (equal risk) -> `vol_target` (10 %/yr, up to 2x) -> `position_caps` (25 % a symbol) |

The idea: trend and momentum sleeves earn in persistent moves and lose in choppy markets, mean-reversion sleeves do the opposite, and the regime gate gives each the symbols whose current state suits it. Equal risk stops the most volatile sleeve from dominating; the vol target keeps the book near 10 % a year; caps stop concentration. Each of these is a hypothesis: compare the stack with each sleeve alone and with buy-and-hold, and remember that every variation tried is another trial.

## Engine parity

Every strategy can run on the reference engine, Backtrader or NautilusTrader (`docs/EXECUTION.md`, section 9). The parity status says how far an outside engine has been shown to trade like the reference. It is measured by a test suite, never typed by hand.

**What is measured.** Each strategy, and a desk-like stack (`stack`, used for composite runs), on each outside engine, on three markets: a synthetic trending one, a synthetic mean-reverting one and a frozen real sample of five ETFs (2021 to 2023). Orders fill at the next open, with market impact on and shorts allowed; same-close fills are tested on the trending market only. The parameters are the suite's own, chosen so that the strategy trades. A case passes when the list of (date, symbol, side, quantity) is identical, final equity is within 0.1 % and daily equity correlates above 0.999.

**How to read it.** The strategy page shows one row per engine; the Lab shows the same badge next to each engine choice.

| Status | Meaning |
| --- | --- |
| exact | Every case passed. The note gives the number of markets on which the strategy traded, the fills compared and the largest equity gap. |
| approximate | A documented difference the engine cannot avoid; the note says which. |
| failing | At least one case differs. Do not trust this engine for the strategy. |
| not tested | No measurement is stored. |

"Exact" covers these cases only. It does not cover your parameters or your data, and it says nothing about whether the strategy makes money. Because the engines share the decision code, it checks execution and accounting, not the signals. A gap of 0 cents is expected (see `docs/EXECUTION.md`, section 9).

**How to refresh it.** Run `just test-parity` after any change in `engines/`, `strategies/` or `core/`. It fails if a measured status or an engine version differs from `src/shadowdesk/engines/parity_status.json`. To rewrite the file:

    uv run pytest -m parity --write-parity-status

The file is written only when every case ran. Commit it with the change. The suite compares statuses and engine versions only, so the trade counts and notes in the file can go stale until it is rewritten.
