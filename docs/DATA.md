# Market data

Providers, storage layout, price bases, calendars, quality checks and universes.
Code: `src/shadowdesk/data/`.

## Providers

| Provider | Role | Bars | Corporate actions | Notes |
| --- | --- | --- | --- | --- |
| `yfinance` 1.9.0 | Primary | Yes | Dividends and splits | Unofficial Yahoo API. Rate limit of one request per second, up to 4 retries with exponential backoff (2, 4, 8, 16 s). `repair=False`: Yahoo's own price "repairs" are off. |
| `stooq` | Fallback | Yes (US listings) | None | As observed on 2026-12-18, Stooq serves a JavaScript proof-of-work page to non-browser clients. The provider detects it and fails with a clear message. It never tries to solve or bypass the challenge. |
| Tiingo | Optional | Not implemented yet | | Needs `TIINGO_API_KEY`. |

Provider order comes from `data.providers` in `config/settings.yaml`. If the primary fails for a symbol, the next provider is tried. The job log and the ingest outcome say so explicitly ("yfinance: … ; data served by fallback stooq").

### Raw prices from a split-adjusted source

Yahoo returns OHLC, volume **and dividends** already divided by every later split. Apple's 2020-08-28 close shows as 124.81 instead of the 499.23 that traded. We request `auto_adjust=False`, then undo the split adjustment (`adjust.unsplit`, `adjust.unsplit_dividends`). Prices before each split are multiplied by its ratio, and volumes and dividends are restated per raw share. The request always runs to today, even when the caller wants an earlier end, so a split dated after the requested window is still undone. Checked against real data: AAPL's raw 2020-08-28 close comes out at 499.23.

## Storage (`var/data/`, never committed)

```
bars/provider=<p>/symbol=<SYM>/bars.parquet     session_date, open, high, low, close, volume,
                                                currency, exchange, ingested_at (UTC)
actions/symbol=<SYM>/actions.parquet            ex_date, type (dividend|split), value
quality/symbol=<SYM>/report.json                latest quality report
```

Writes are atomic: a temp file is written, then renamed. Queries go through DuckDB 2.0 over the Parquet files: coverage, latest session and date-range reads. Each connection is set to `TimeZone = 'UTC'`, so timestamps never come back in the machine's local zone. Transforms use Polars. pandas appears only at the yfinance and exchange_calendars boundaries.

## Ingestion rules

- **Completed sessions only.** The last ingestible session is the latest one whose official close (from `exchange_calendars`, half-days included) has passed. A bar for a session still trading is dropped, because its "close" is just the latest price.
- **Incremental.** An update re-fetches from `overlap_sessions` (5) sessions before the last stored bar to today, then appends new sessions. A symbol already holding the last completed session is not fetched at all.
- **Revisions are visible, never silent.**
  - A different **price** in the overlap means the provider restated history, so the symbol is fully re-ingested. The job log says why.
  - So does a corporate action newly reported on or before the last stored bar, or a changed action value.
  - A different **volume** only, which happens when consolidated volume arrives late, replaces those overlap rows. The job log states how many.
- **Full re-ingest** (a button on the Data page, with confirmation) downloads everything again. Bars that did not change keep their original `ingested_at`.
- Bars from a fallback provider without corporate actions never overwrite the stored actions.

## Price bases (computed on read)

- `adjusted` (the research default) is back-adjusted with the Yahoo/CRSP convention:
  - a dividend `D` with previous close `C` gives a factor `1 - D/C` on all earlier prices;
  - a split with ratio `r` gives a factor `1/r` on earlier prices and `r` on earlier volumes.

  Only actions up to the end of the requested window are used, so the result is point-in-time. Verified: our adjusted SPY closes match Yahoo's "Adj Close" to the cent on 2010-01-04, 2015-06-01, 2020-03-23 and 2026-12-17. Actions that cannot be applied are returned as notes, never dropped: no earlier bar, a dividend at or above the previous close, or a non-positive ratio.
- `raw_with_actions` (the paper-account default) is raw bars plus the actions inside the window. The engine credits dividends and rescales positions.

## Calendars

`exchange_calendars` 4.13.4, with history from 1990 (the library default is only 20 years). Symbols without a suffix map to `XNYS` and USD (NYSE Arca ETFs trade XNYS sessions; XNAS has the same sessions). `.PA` maps to `XPAR` and EUR.

## Quality checks (every ingest)

| Check | Status when triggered | Rule |
| --- | --- | --- |
| `non_session_dates` | error | A bar on a date that is not a session of the symbol's calendar |
| `duplicate_dates` | error | More than one bar for a session |
| `missing_sessions` | warn; error if a gap reaches 5 consecutive sessions | Calendar sessions between the first and last bar with no bar |
| `non_positive_prices` | error | Open, high, low or close missing, NaN or ≤ 0 |
| `ohlc_inconsistent` | error | `high < max(open, close, low)` or `low > min(open, close, high)`, with 1e-6 relative tolerance |
| `zero_volume` | warn | Volume missing or ≤ 0 |
| `extreme_returns` | warn | \|close-to-close return\| > 25 % on a day with no corporate action |
| `stale_prices` | warn | 3 or more identical consecutive closes |
| `split_mismatch` | error | A recorded split whose previous close / open is not within ×1.35 of the ratio, or a split-like jump (within 5 % of 2, 3, 4, 5, 7, 8, 10, 15 or 20, or their inverses) with no recorded split |
| `invalid_dividends` | error | A dividend ≤ 0 or ≥ the previous close |
| `action_dates` | warn | A corporate action inside the history but on a date with no bar |
| `provider_limits` | warn | The provider supplies no corporate actions (Stooq) |

A symbol with an `error` will be excluded from runs unless the run stores an explicit acknowledgment.

What to expect on real data (core_etf_us, 2026-12-18): no errors. `stale_prices` warnings appear on low-volatility funds, SHY above all, whose cent-rounded closes genuinely repeat. `extreme_returns` warnings appear on real market events: USO on 2020-03-09 and 2020-04-21, SLV on 2026-01-30.

## Snapshot hashing

`MarketDataStore.content_hash(symbol, provider, start, end)` is the SHA-256 of the bars' values and the actions in the range. Floats are written with `repr`, which is exact and stable, and `ingested_at` is excluded. `snapshot_hash(symbols, start, end)` combines the content hashes of every symbol a run reads. It is recorded on each run; if it differs on a re-run, the UI warns.

## Universes

Built-in, versioned YAML files in `config/universes/<name>.v<N>.yaml`: `core_etf_us`, `sectors_us`, `pairs_candidates`, `megacap_us`. New universes and new versions created in the UI go to `var/universes/` (local state). A version is immutable: saving identical content is refused, and any change creates version N+1. Universes holding individual stocks (`stock`, `mixed`) carry a survivorship-bias warning and need a `selection_date`. `megacap_us` v1 was hand-picked on 2026-12-18 from well-known large caps. It is not a ranked market-cap snapshot or an index membership list.

`sectors_us` includes XLRE (listed 2015) and XLC (listed 2018), so not every member has 10 years of history.
