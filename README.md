<div align="center">

<img src="web/public/favicon.svg" width="72" alt="Shadow Desk logo">

# Shadow Desk

**A quantitative trading lab that runs on your laptop and tries hard to prove your backtest wrong.**

Backtest systematic strategies on real end-of-day data, stress-test the results,<br>
then let the survivors trade paper money, one session per day.

![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![React 19](https://img.shields.io/badge/React-19-149ECA?logo=react&logoColor=white)
![TypeScript strict](https://img.shields.io/badge/TypeScript-strict-3178C6?logo=typescript&logoColor=white)
![Runs locally](https://img.shields.io/badge/runs-100%25%20local-0b0f14)
![Paper only](https://img.shields.io/badge/trading-paper%20only-34d399)

[Quick start](#quick-start) · [Tour](#the-tour) · [Strategies](#the-strategy-library) · [Under the hood](#under-the-hood) · [Docs](#documentation)

</div>

![SMA crossover on SPY: candles, moving averages and every fill, under the run's metrics](docs/images/run-price.png)

## Why another backtester?

Because a good-looking equity curve is easy to produce. Try enough parameters, forget the costs, peek at tomorrow's close by accident, and anything looks like alpha.

Shadow Desk is built around the awkward questions:

| The question | What the app does about it |
| --- | --- |
| Did the strategy see the future? | Strategies read prices only through a point-in-time view that raises an error on any later date. A test per strategy checks that cutting off the future never changes a past decision. |
| Did I just try until something worked? | Every configuration you run is counted. The trial count and the **Deflated Sharpe Ratio** sit next to every headline Sharpe. |
| Is it one lucky parameter? | Sweeps draw a heatmap and mark the plateaus, where the neighbours work too. |
| Would I have picked those parameters at the time? | Walk-forward analysis chooses on the past and scores on what came next. |
| Is the simulator itself right? | The same strategy runs on three engines, and a parity suite compares them trade by trade. |
| Does it survive costs? | Commission and spread are on by default. A run without them is labelled *frictionless*. |

And when it still looks good, you promote it to a paper account and see how it does from here.

> [!NOTE]
> **Paper only, by design.** There is no broker connection and no way to place a real order.

## Quick start

You need [uv](https://docs.astral.sh/uv/), [Node.js 26](https://nodejs.org/) with [pnpm](https://pnpm.io/), and [just](https://just.systems/). uv fetches Python 3.12 for you.

```sh
git clone https://github.com/IssamChafiq/shadow-desk.git
cd shadow-desk
just setup    # Python and web dependencies, git hooks, test browser
just start    # builds the UI, then serves everything on http://127.0.0.1:8000
```

No account, API key or database server is needed. Then, in the browser:

1. **Data**: pick `core_etf_us` and click **Refresh universe**. This downloads the full daily history of 15 ETFs, back to 1993 for SPY.
2. **Lab**: keep the default SMA crossover and click **Run backtest**.
3. Open the run, look at the trades, then click **Sweep this run** and see how well that Sharpe holds up.

For the **Desk Stack** preset or sector momentum, refresh `sectors_us` as well.

## The tour

### Lab: set up an experiment

Choose a strategy or stack several, add overlays, pick a universe and a period, and set the costs and the engine. Parameter forms are generated from each strategy's own schema. The app tells you which trial number you are about to spend, before you spend it.

![The Lab, with strategy, parameters, overlays and the trial counter](docs/images/lab.png)

### Runs: every number, next to the benchmark

Each run is compared with buy and hold under the same costs, and always states its engine, price basis, fill timing and costs. In this one, sector momentum made 379 % and still trailed SPY. The app is not here to flatter you.

![A sector momentum run with its metrics and its equity curve against SPY](docs/images/run-overview.png)

From there you can inspect the trades with the reason for each one, the positions, monthly returns, drawdowns and a full double-entry ledger, or clone the run back to the Lab.

### Compare: up to six runs side by side

Curves rebased on their common sessions, drawdowns, return correlations and a full metrics table. If the runs do not share the same assumptions, the page says so.

![Three strategies compared: growth, drawdowns and correlations](docs/images/compare.png)

### Validation: try to break it

**Sweeps** test up to 200 parameter combinations. A diamond marks a robust plateau: a good value whose neighbours are good too. Here the best single cell (0.50) is not one of them.

<div align="center"><img src="docs/images/sweep.png" width="640" alt="Sharpe heatmap of an SMA crossover sweep, with plateau cells outlined"></div>

**Walk-forward** re-chooses the parameters in each window and joins the out-of-sample periods into one curve. Here the strategy kept 75 % of its in-sample Sharpe.

![Walk-forward: out-of-sample equity by window, with the parameters chosen in each](docs/images/walk-forward.png)

**Robustness** puts confidence intervals on the results with a block bootstrap, then re-runs the strategy at 0 to 3 times the costs and from 13 different start dates.

![Bootstrap intervals and cost sensitivity](docs/images/robustness.png)

**The vault** locks away a period of data. Research runs that touch it are refused until you unlock it, with a written reason. Unlocking is permanent, logged, and tags every later result. It is there for the one final test.

### Paper accounts: what did my strategies do today?

Promote a run and it becomes a paper account. After each US close the scheduler fetches the new prices, fills yesterday's orders at the open, marks the book and queues tomorrow's orders. If the app was closed, click **Run today** and it catches up.

![The Today page: one card per paper account](docs/images/today.png)

Each session goes into an append-only journal, protected by database triggers. Sessions computed after the fact are marked as backfilled, so a simulated past never passes for a live record.

![The journal calendar: daily profit and loss, with one session open](docs/images/journal.png)

Behind it is real bookkeeping: debits equal credits, to the cent, at every close. Every entry says why the trade happened.

![The double-entry ledger of a paper account](docs/images/ledger.png)

### Strategies: the reasoning, not just the rules

Every strategy has a page with its economic rationale, exact rules, parameters, academic references, engine parity and, most usefully, **when it loses**.

![The Cross-Sectional Momentum page](docs/images/strategy.png)

## The strategy library

| Strategy | Family | In one line |
| --- | --- | --- |
| SMA Crossover | Trend | Long while the 50-day average is above the 200-day |
| Time-Series Momentum | Trend | Follow each asset's own 12-month trend, scaled by volatility |
| Cross-Sectional Momentum | Momentum | Hold the top 30 % by 12-1 month return |
| Dual Momentum | Allocation | The stronger of US and international equity, or bonds when neither beats T-bills |
| Risk Parity | Allocation | Inverse-volatility weights across asset classes |
| Z-Score Mean Reversion | Mean reversion | Buy two standard deviations below the 20-day mean, with an ATR stop |
| RSI(2) Pullback | Mean reversion | Buy short dips inside a long uptrend |
| Bollinger Reversion | Mean reversion | Buy the lower band, only in ranging markets |
| Cointegrated Pairs | Statistical arbitrage | Dollar-neutral spreads that pass a rolling cointegration test |
| Buy and Hold | Benchmark | The one to beat |

**Overlays** reshape what a strategy asks for: regime gate, trailing and time stops, ensemble, volatility target (EWMA or GARCH), position caps and drawdown brake.

**The Desk Stack** is a one-click preset that combines four strategies with a regime gate, equal-risk weighting, a 10 % volatility target and position caps. It is a starting point to test, not a recommendation.

<details>
<summary><b>Adding your own strategy</b></summary>

<br>

A strategy is a small class: metadata, a Pydantic parameter model, and one method that turns a point-in-time view into target weights. It never touches orders, cash or fills. The heart of an equal-weight trend rule looks like this:

```python
def on_session_close(self, view, state, params):
    closes = view.matrix("close", params.slow)  # sessions x symbols, nothing after today
    fast, slow = closes[-params.fast:].mean(axis=0), closes.mean(axis=0)
    held = [s for s, f, sl in zip(view.symbols, fast, slow) if f > sl]
    return TargetPortfolio(
        as_of=view.as_of,
        weights={s: 1 / len(held) for s in held},
        reasons={s: "fast average above slow average" for s in held},
    )
```

Once registered, it gets a generated form in the Lab, a page in the library, sweeps, walk-forward and paper accounts. See [`sma_cross.py`](src/shadowdesk/strategies/trend/sma_cross.py) for a complete example.

</details>

## Under the hood

```mermaid
flowchart LR
    UI["Web UI<br/>React, TypeScript"] <-->|"REST + live events"| API["API<br/>FastAPI"]
    API <--> DB[("SQLite<br/>jobs, runs, journal")]
    DB <--> W["Worker<br/>process pool, scheduler"]
    W --> S["Strategies + overlays<br/>target weights"]
    S --> E["Engines<br/>Reference, Backtrader, NautilusTrader"]
    P[("Parquet + DuckDB<br/>daily bars")] -->|"point-in-time view"| S
    Y["Yahoo Finance"] --> P
```

**One strategy, three engines.** Strategies only produce target weights. The in-house reference engine, Backtrader and NautilusTrader each execute them under the same rules. On the parity suite's three test markets, every strategy makes identical trades on all of them.

**Fills you could have had.** Decide after the close, fill at the next open. Whole shares, sells before buys, and a rebalance band to avoid pointless trades. Borrowing cash or shorting costs money.

**Data you can question.** Raw prices are stored as traded and adjusted on read. Each download is checked for missing sessions, bad bars, stale prices and unexplained jumps, and symbols with errors are left out of runs unless you accept them.

**Reproducible runs.** Each run stores its full configuration, code version and a hash of the data it used.

**Tested.** 881 Python tests, 289 front-end tests, 100 engine parity tests and 9 end-to-end browser tests, with strict typing on both sides.

| Layer | Built with |
| --- | --- |
| Front end | React 19, TypeScript, Vite, TanStack Query, Tailwind CSS, shadcn/ui, ECharts, Lightweight Charts |
| Back end | Python 3.12, FastAPI, Pydantic, SQLAlchemy, SQLite |
| Data and numerics | Polars, DuckDB, Parquet, NumPy, SciPy, statsmodels, arch |
| Engines | In-house reference, Backtrader, NautilusTrader |
| Quality | pytest, Hypothesis, mypy, Ruff, Vitest, Playwright |

## Commands

| Command | What it does |
| --- | --- |
| `just start` | Production build on http://127.0.0.1:8000 |
| `just dev` | Development mode with auto-reload, UI on http://127.0.0.1:5173 |
| `just check` | Lint, types, tests and API client drift |
| `just test-parity` | Compare the three engines |
| `just e2e` | Browser tests on synthetic data |

Defaults such as costs, schedule and worker processes are in [`config/settings.yaml`](config/settings.yaml), and costs, schedule and vault dates can be changed on the Settings page. The server listens on `127.0.0.1` only, and your data stays in the local `var/` folder.

## Good to know

- **Daily bars only.** No intraday data, options, futures or crypto.
- **Prices come from Yahoo Finance** through `yfinance`, which is unofficial and occasionally has a bad day. The app says so when a download fails.
- **Developed on Windows.** The recipes are written to work on macOS and Linux too, but have not been tested there.
- **Survivorship bias is real.** The large-cap universe is built from today's winners, and the app warns you about it. ETF universes suffer less.

**Next on the list:** purged k-fold cross-validation, meta-labelling and a regime-switching overlay.

## Documentation

| Guide | What is in it |
| --- | --- |
| [Strategies](docs/STRATEGIES.md) | Rules, rationale and failure modes of every strategy and overlay |
| [Validation](docs/VALIDATION.md) | What each test means, and what it cannot tell you |
| [Execution](docs/EXECUTION.md) | Fills, costs, leverage, the ledger and a worked example to the cent |
| [Data](docs/DATA.md) | Providers, price adjustment, quality checks and universes |
| [Jobs](docs/JOBS.md) | How background work is queued, run and cancelled |

---

<div align="center">
<sub>Shadow Desk is a research and learning tool, not investment advice. The screenshots show simulated results on historical data, and past performance does not predict future results.</sub>
<br><br>
<sub>Built by <a href="https://github.com/IssamChafiq">Issam Chafiq</a></sub>
</div>
