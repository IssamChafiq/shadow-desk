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
def ingest(
    universe: Annotated[str, typer.Option(help="Universe to refresh.")] = "core_etf_us",
    full: Annotated[bool, typer.Option(help="Re-download the whole history.")] = False,
) -> None:
    """Refresh a universe's market data (maintenance; the Data page does the same)."""
    from shadowdesk.api.main import build_data_service
    from shadowdesk.data.ingest import IngestStatus
    from shadowdesk.log import configure_logging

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
