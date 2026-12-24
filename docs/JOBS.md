# Jobs

Long operations (backtests, data refreshes, validation studies) are jobs. The API queues them and returns a `job_id`; a separate worker process runs them.

## Processes

`just dev` starts three processes:

| Name | Command | Role |
| --- | --- | --- |
| api | `shadowdesk api --reload` | HTTP API on 127.0.0.1:8000, queues jobs, streams progress |
| worker | `shadowdesk worker --reload` | Claims queued jobs and runs them in child processes |
| web | `pnpm run dev` | Vite dev server on 127.0.0.1:5173 |

`just start` runs the API (serving the built UI) and the worker. If the worker is not running, jobs stay queued: the top bar's Jobs drawer and the Data page say "Worker offline".

Both the API and the worker apply database migrations at startup. `just db-migrate` does it by hand.

## Lifecycle

```
queued ──► running ──► succeeded
   │          ├──────► failed      (error, or interrupted by a crash)
   └──────────┴──────► cancelled
```

- **Lanes.** `compute` (backtests) runs `worker.processes` jobs at once (default 3). `data` (refreshes) runs one at a time, because a refresh writes the market-data store. `study` (sweeps, walk-forwards and robustness analyses) also runs one at a time, because one study can use several processes. Within a lane, jobs start in submission order.
- **Cancel.** `POST /jobs/{id}/cancel`. A queued job is cancelled at once. A running job stops at its next step, within about 0.25 s.
- **Shutdown.** Ctrl+C on the worker cancels its running jobs ("the worker is shutting down").
- **Crash.** A running job whose worker stops sending heartbeats for 30 s is marked failed: "Interrupted: the worker stopped before the job finished (start it again)". It is never re-run automatically, so no trial is added silently.

## Studies

A study is one job of kind `sweep`, `walk_forward` or `robustness` (what they compute: [VALIDATION.md](VALIDATION.md)).

- **Processes.** The job starts alone and times its first points. If the rest would take more than 20 s, it starts a pool of `worker.processes - 1` processes, provided that is at least 2. With `worker.processes` at 1 or 2, a study always runs in a single process. The results are identical either way.
- **At the same time.** The `study` lane has its own slot: a study does not take one from backtests, so both together can use more processes than `worker.processes`.
- **Cancel.** The pool stops first, so the job can take a few seconds to end. The points that already ran are still recorded as trials: they were looked at.
- **Crash.** If the job process dies, its pool processes end within seconds, and the study reads as failed. No trial is recorded then.
- **Result.** `var/results/studies/<study_id>.json`, written before the study counts as finished. The state shown for any other study is that of its job.

Settings in `config/settings.yaml`, section `worker`:

| Key | Default | Meaning |
| --- | --- | --- |
| `processes` | 3 | Backtests run in parallel; a study uses at most one less |
| `poll_interval_s` | 0.25 | How often the worker looks for queued jobs |
| `heartbeat_s` | 5 | Heartbeat period of the worker and its running jobs |
| `stale_after_s` | 30 | Silence after which a running job is failed and a worker counts as offline |

## API

| Method & path | Purpose |
| --- | --- |
| `GET /jobs?limit&state&kind` | Recent jobs, newest first, without events |
| `GET /jobs/{id}` | One job with its last 500 events |
| `GET /jobs/{id}/events` | Server-Sent Events: replay after `Last-Event-ID` or `?after=`, then live, ending on a final state |
| `POST /jobs/{id}/cancel` | Cancel |
| `GET /health` | `worker_online`, `queued_jobs`, `running_jobs` |

Each SSE event has `id` (the event id), `event` (`log`, `progress` or `state`) and `data` (a `JobEvent` as JSON). A comment line is sent every 15 s while nothing happens.

A finished backtest's `result` is `{"run_id": …, "summary": …}`; a refresh's result lists the symbols that failed; a study's is `{"study_id": …, "summary": …}`.

## UI

- **Jobs drawer** (top bar). The button shows the number of active jobs. The drawer lists active jobs with live progress, log and Cancel, then recent ones with a link to their run.
- **Toasts.** A job that ends while the app is open raises a toast (with "Open run" for backtests), on any page. Related data (coverage, quality, runs list) refreshes.
- **Live updates.** `useJobStream` (`web/src/features/jobs/`) reads the generated `streamJobEvents` client and merges events into the `getJob` query cache. When the stream is unavailable it polls every second and says so.

## Adding a job kind

1. Write a handler `(services, payload, ctx) -> result` in `src/shadowdesk/jobs/handlers.py` and add it to `HANDLERS` and `LANES`.
2. Call `ctx.progress(fraction, message)` often (throttled) and `ctx.report(message, level=…)` for lines that must appear. Call `ctx.raise_if_cancelled()` between steps.
3. Return a JSON-serialisable result. Add a case to `invalidateAfterJob` in `web/src/features/jobs/jobStatus.ts` for the queries the job changes.
