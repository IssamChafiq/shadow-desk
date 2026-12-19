# Execution model, ledger and metrics

How a backtest turns a strategy's targets into trades, cash and a balanced set of books.
The code lives in `core/` (types, `DataView`, execution model, ledger, portfolio), `engines/reference/` (the event loop), `analytics/` (metrics) and `runs/` (orchestration and storage).

## 1. What a strategy sees

A strategy reads market data only through a `DataView` bounded by `as_of`, the session whose close it has just observed. Any read of a later date raises `LookAheadError`. The arrays it receives are read-only.

Signals are computed on **point-in-time adjusted prices**. The adjusted price of session `t`, as seen on `as_of`, is:

    raw(t) x C(as_of) / C(t)

`C(t)` is the product of every dividend factor `1 - D / previous close` and split factor `1 / ratio` with an ex-date on or before `t`. Each factor uses only the close before its ex-date, so it is known on the ex-date itself. Cutting the data after `as_of` leaves these numbers bit-for-bit identical. A test checks that they equal the store's `back_adjust` applied to the truncated data.

`raw` prices (`adjusted=False`) are also available, for rules that need the price that actually traded.

## 2. One session of the reference engine

For each session `t` of the run, in this order:

| Step | What happens |
| --- | --- |
| 1. Corporate actions | `raw_with_actions` only. Splits first: the share count is multiplied by the ratio. Without fractional shares, the remainder is paid as cash in lieu at the session's open. Then dividends are credited as cash to whoever holds the share at the start of the ex-date; a short pays them. On `adjusted` they are already in the prices. |
| 2. Open | Orders decided after the close of `t-1` fill at the open of `t` (`next_open`). Sells first, then buys. |
| 3. Accruals | Borrow fee on shorts (default 50 bps a year, divided by 252 sessions). Interest on positive cash at the run's cash rate (default 0, "risk-free: none"). |
| 4. Close | Every position is marked to the close. The ledger is reconciled to the cent against the portfolio. A mismatch stops the run: it is a bug, never a tolerance. |
| 5. Decision | The strategy sees data up to the close of `t` and returns a `TargetPortfolio`. Orders are planned. With `same_close` they fill immediately at the close (labelled "optimistic"); otherwise they wait for step 2 of `t+1`. An order decided on the last session is recorded as `pending`. |

Fill and mark prices depend on the basis. `raw_with_actions` uses the raw prices that traded. `adjusted` uses prices back-adjusted as of the run's last session, the classic research series. Share counts on `adjusted` therefore depend slightly on later dividends. The strategy's decisions never do, because they come from its point-in-time `DataView`.

A held symbol with no bar on a session is marked at its last known close, and the run shows a warning. An order for a symbol with no price at the fill is skipped, also with a warning.

## 3. From target weights to orders

`plan_orders` compares the target with the current weights (position value at the close divided by equity):

1. `TargetPortfolio.keep()` means "change nothing": no orders.
2. Negative weights are set to zero unless the strategy declares `can_short` **and** the run sets `allow_short`.
3. If gross exposure (the sum of |weights|) exceeds `gross_cap` (default 1.0, at most 2.0), every weight is scaled down pro rata. A cap above 1 is only accepted with a `vol_target` overlay, and that overlay raises the run's cap to its `max_leverage` (section 4a).
4. A target of exactly zero on a held position is always executed: a full exit is never blocked by the band.
5. Any other change smaller than the rebalance band (default 2 % of equity) is skipped. This applies to entries as well as adjustments.

Sizing happens at the fill, once the price is known:

    shares = floor(weight x equity / fill price)        (toward zero; fractional shares off by default)

Equity is valued at the fill's reference prices (the open, or the close for `same_close`).

If the buys cost more than the buying power after the sells (the cash, plus the margin loan of section 4a when the cap exceeds 1), every buy is scaled down pro rata and the run warns. The band then applies to the scaled trade: a buy that shrinks below 2 % of equity is skipped. Without this rule, drift would trigger a tiny buy paying the minimum commission at almost every session.

## 4. Costs

| Cost | Formula | Default |
| --- | --- | --- |
| Commission | `max(min fee, bps x notional)`, per order | 5 bps, minimum 1.00 |
| Slippage | `half_spread_bps + impact_k x sigma_daily x sqrt(participation)`, applied against the trader | 2 bps, impact off |
| Borrow | short market value x bps / 252, each session | 50 bps a year |
| Cash interest | positive cash x rate / 252, each session | 0 (off) |
| Margin interest | negative cash x (cash rate + margin spread) / 252, each session | spread 100 bps a year |

`sigma_daily` and the average daily volume behind `participation` come from the 20 sessions before the fill, never from the fill session itself. A run with no commission, spread or impact is labelled **frictionless**.

## 4a. Leverage and margin

Leverage is a margin loan with a cost:

- **Buying power** = cash + max(0, `gross_cap` - 1) x equity. With a cap of 1.5 the account may borrow up to half its equity, so long positions can reach 150 % of equity. With a cap of 1 nothing is borrowed: buys are limited to the cash.
- **Borrowed cash pays interest**: while cash is negative, each session posts `|cash| x (cash_rate_annual + margin_spread_bps_per_year / 10,000) / 252` to the `margin_interest` account. It appears in the run's costs and its ledger.
- **Who may lever**: a gross cap above 1 needs a `vol_target` overlay, which raises the run's cap to its `max_leverage` (default 2.0). The vol target then decides each day how much of that room to use. The cap is shown in the assumptions ("Leverage: gross cap 2x, margin ...").
- The benchmark is never levered: it runs with a cap of at most 1.

Simplifications, stated: no maintenance margin or margin calls (the cap bounds the loan instead), and short-sale proceeds count as cash, as before.

## 5. The ledger

Double entry in integer cents (`core/money.py` rounds half up on the decimal form of each amount). Every event posts a balanced entry. Debits are positive, credits negative.

| Account | Side | Meaning |
| --- | --- | --- |
| `capital` | credit | Starting capital |
| `cash` | debit | Cash, including short-sale proceeds |
| `positions:<SYM>` | debit | Position at cost, valued at the reference price (negative for a short) |
| `positions_mtm` | debit | Fair-value adjustment: market value minus cost, for the whole book |
| `fees` | debit | Commissions |
| `slippage` | debit | Spread and impact paid versus the reference price |
| `borrow_cost` | debit | Borrow fees on shorts |
| `dividends` | credit | Dividends received (a debit when paid on a short) |
| `interest` | credit | Interest on cash |
| `margin_interest` | debit | Interest paid on borrowed cash |
| `realized_pnl` | credit | Gains on closed positions (losses are debits) |
| `unrealized_pnl` | credit | Gains on open positions, marked at the close |

Postings, with `v` the quantity valued at the reference price and `f` at the fill price, both signed by the trade's quantity:

- **Opening a position:** `positions +v`, `slippage +(f - v)`, `cash -f`.
- **Closing a position:** `positions -r` (the cost relieved, pro rata for a partial close), `slippage +(f - v)`, `realized_pnl +(v + r)`, `cash -f`.
- **Commission:** `fees +c`, `cash -c`.
- **Dividend:** `cash +q x D`, `dividends -q x D`.
- **Mark to market:** `positions_mtm` moves to "market value minus cost", against `unrealized_pnl`.

A trade that goes from long to short is booked as a close followed by an open.

Checked at every close:

- `sum of debits = sum of credits`;
- `cash + sum(qty x close) = cash + positions + positions_mtm` (the ledger's assets), which also equals capital plus income minus expenses.

## 6. Worked example (tested to the cent)

The setup: 10,000.00 of capital, symbol FAKEA, default costs, `raw_with_actions`, `next_open`. The strategy targets 100 % after the first close and 0 after the fifth.

| Session | Open / close | Event | Cash | Shares | Equity |
| --- | --- | --- | --- | --- | --- |
| 2024-01-02 | 100 / 100 | Decide: target 100 % | 10,000.00 | 0 | 10,000.00 |
| 2024-01-03 | 101 / 102 | Buy 98 at 101.0202 (101 + 2 bps): 9,899.98 paid, of which 1.98 slippage; commission 4.95 | 95.07 | 98 | 10,091.07 |
| 2024-01-04 | 102 / 103 | Dividend 0.50 x 98 = 49.00 | 144.07 | 98 | 10,238.07 |
| 2024-01-05 | 51.5 / 52 | 2-for-1 split: 98 to 196 shares, cost unchanged | 144.07 | 196 | 10,336.07 |
| 2024-01-08 | 53 / 54 | Decide: target 0 | 144.07 | 196 | 10,728.07 |
| 2024-01-09 | 54 / 55 | Sell 196 at 53.9892 (54 - 2 bps): 10,581.88 received, 2.12 slippage; commission 5.29 | 10,720.66 | 0 | 10,720.66 |

Ledger at the end:

- realized P&L 686.00 = 196 x 54 − 9,898.00 of cost;
- dividends 49.00;
- fees 10.24;
- slippage 4.10.

Check: 10,000 + 686 + 49 − 10.24 − 4.10 = **10,720.66**.

The same toy on the `adjusted` basis, with the `same_close` timing, and frictionless, is in `tests/unit/engines/test_reference_engine.py`.

## 7. Metrics

`analytics/` computes every metric from the equity curve and the fills, never from engine internals. All use 252 sessions a year and simple daily returns after all costs. Each metric's definition is returned with the run (`metric_definitions`) for tooltips.

- **Round trips** run from flat to flat in one symbol. Their P&L is the net cash flow: sale proceeds minus purchase cost minus commissions, plus dividends received while open. Hit rate, profit factor, average win and loss, and holding period come from them. Positions still open at the end are counted separately.
- **Turnover** is `(sum of |traded value| / 2) / mean equity`, annualised.
- **Cost drag** is CAGR with commissions and slippage added back, minus the actual CAGR.
- **Beta, correlation and alpha** come from an OLS regression of daily excess returns on the benchmark's.
- **PSR** (Bailey & López de Prado, 2012) is the probability that the true Sharpe ratio is above 0, given the sample length, skewness and kurtosis.
- **The Deflated Sharpe Ratio** comes with the trial registry. It needs the variance of Sharpe ratios across a family's trials.

## 8. Runs

`POST /api/v1/runs` validates the request immediately and returns field-level 422 errors. Errors include an unknown strategy, invalid parameters, an unknown universe, symbols on several calendars, and symbols without usable data. The run itself executes as a job.

1. The strategy, parameters (defaults filled in) and universe version are resolved and frozen into the stored `RunConfig`. Its hash identifies the inputs.
2. Symbols without data are excluded. So are symbols with data-quality errors, unless they are listed in `acknowledged_quality_errors`. Every exclusion is recorded on the run.
3. History before the start is loaded for the strategy's warm-up (200 sessions for `sma_cross`).
4. The benchmark (buy and hold of SPY by default) runs through the same engine, costs and basis.
5. The record stores:
   - the config, its hash and the `data_snapshot_hash`;
   - the assumptions: engine, basis, fill timing, costs, frictionless flag, risk-free rate, trial count and research family;
   - metrics, benchmark metrics, costs paid and warnings;
   - Parquet tables: equity, fills, orders, targets, positions, actions and ledger.

   Everything is written under `var/results/runs/<run_id>/`.

The trial count is the number of stored runs in the same research family (strategy plus universe), this one included.

**Performance:** 10 years x 30 symbols of `sma_cross` runs in 1.6 to 1.8 s on the development machine.
