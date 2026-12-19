# Shadow Desk

A local, single-user quantitative trading laboratory for end-of-day data. It backtests a library of systematic strategies across several engines with identical execution semantics, validates them with anti-overfitting tooling (walk-forward, purged CV, Deflated Sharpe Ratio), and runs **paper accounts** forward one session per day.

**Paper only.** No broker connection, no real orders, ever.

## Requirements

- Python 3.12 (managed by [uv](https://docs.astral.sh/uv/))
- Node.js 26 LTS and [pnpm](https://pnpm.io/)
- [just](https://just.systems/)

## Run it

```sh
just setup   # install Python and web dependencies, pre-commit hooks
just dev     # 3 processes: API on http://127.0.0.1:8000, job worker, UI on http://127.0.0.1:5173
just start   # production build of the UI, served by the API on http://127.0.0.1:8000, plus the worker
just check   # lint, types, tests (the gate for every commit)
```

The API binds to `127.0.0.1` only. Backtests and data refreshes run in the worker; see `docs/JOBS.md`.
