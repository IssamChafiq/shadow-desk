"""Thin command-line interface for setup and maintenance.

Normal use happens in the web UI; these commands start processes and generate
artefacts for development.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer
import uvicorn

from shadowdesk.settings import PROJECT_ROOT, get_settings

app = typer.Typer(
    name="shadowdesk",
    help="Shadow Desk — local, paper-only quantitative trading laboratory.",
    no_args_is_help=True,
    add_completion=False,
)


@app.command()
def api(
    reload: Annotated[bool, typer.Option(help="Reload on source changes (development).")] = False,
) -> None:
    """Start the API server on 127.0.0.1 (never on a public interface)."""
    settings = get_settings()
    uvicorn.run(
        "shadowdesk.api.main:create_app",
        factory=True,
        host=settings.api.host,
        port=settings.api.port,
        reload=reload,
        reload_dirs=[str(PROJECT_ROOT / "src")] if reload else None,
    )


@app.command()
def openapi(
    out: Annotated[
        Path, typer.Option(help="Where to write the OpenAPI schema (JSON).")
    ] = PROJECT_ROOT / "web" / "openapi.json",
) -> None:
    """Write the OpenAPI schema used to generate the typed web client (``just gen-client``)."""
    from shadowdesk.api.main import create_app

    schema = create_app(web_dist=None).openapi()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(schema, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )
    typer.echo(f"OpenAPI schema written to {out}")


@app.command()
def worker(
    reload: Annotated[bool, typer.Option(help="Restart on source changes (development).")] = False,
) -> None:
    """Run queued jobs (backtests, data refreshes) until stopped with Ctrl+C."""
    if reload:
        from watchfiles import run_process

        run_process(PROJECT_ROOT / "src", target=_run_worker)
        return
    _run_worker()


def _run_worker() -> None:
    import signal
    import threading

    from shadowdesk.jobs.worker import process_worker
    from shadowdesk.log import configure_logging
    from shadowdesk.paper.scheduler import Scheduler
    from shadowdesk.services import build_services

    settings = get_settings()
    configure_logging(settings.paths.logs_dir)
    services = build_services(settings)
    scheduler = Scheduler(
        queue=services.queue, paper=services.paper, schedule=services.settings.schedule
    )
    job_worker = process_worker(services.queue, settings.worker, scheduler)

    def stop(_signum: int, _frame: object) -> None:
        job_worker.stop(timeout=0)

    for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), stop)
    typer.echo(
        f"Worker {job_worker.worker_id}: up to {settings.worker.processes} backtests in parallel. "
        "Ctrl+C to stop."
    )
    thread = threading.Thread(target=job_worker.run, name="job-worker")
    thread.start()
    while thread.is_alive():
        thread.join(0.5)  # short joins keep the main thread responsive to signals
    services.close()


db_app = typer.Typer(help="Application database maintenance.", no_args_is_help=True)
app.add_typer(db_app, name="db")


@db_app.command("upgrade")
def db_upgrade() -> None:
    """Apply pending migrations to the application database (``just db-migrate``)."""
    from shadowdesk.db.engine import Database
    from shadowdesk.db.migrate import upgrade

    settings = get_settings()
    db = Database(settings.paths.db_path)
    try:
        revision = upgrade(db)
    finally:
        db.dispose()
    typer.echo(f"Database {settings.paths.db_path} is at revision {revision}.")


@app.command()
def ingest(
    universe: Annotated[str, typer.Option(help="Universe to refresh.")] = "core_etf_us",
    full: Annotated[bool, typer.Option(help="Re-download the whole history.")] = False,
) -> None:
    """Refresh a universe's market data (maintenance; the Data page does the same)."""
    from shadowdesk.data.ingest import IngestStatus
    from shadowdesk.log import configure_logging
    from shadowdesk.services import build_data_service

    settings = get_settings()
    configure_logging(settings.paths.logs_dir)
    service = build_data_service(settings)
    symbols = service.universes.get(universe).symbols
    outcomes = service.ingestor().refresh_many(
        symbols,
        full=full,
        on_progress=lambda done, total, o: typer.echo(
            f"[{done}/{total}] {o.symbol}: {o.status.value} "
            f"{o.first_date or ''} {o.last_date or ''} {o.error or ''}".rstrip()
        ),
    )
    failed = [o.symbol for o in outcomes if o.status is IngestStatus.FAILED]
    if failed:
        typer.echo(f"Failed: {', '.join(failed)}", err=True)
        raise typer.Exit(code=1)


if __name__ == "__main__":
    app()
