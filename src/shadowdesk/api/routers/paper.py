"""Paper accounts: promote, list, rename, archive, equity and ledger."""

from __future__ import annotations

import datetime as dt
from typing import Any, Literal, cast

from fastapi import APIRouter, HTTPException, Query, status
from fastapi.exceptions import RequestValidationError

from shadowdesk.api.deps import JobQueueDep, ServicesDep
from shadowdesk.api.paper_views import (
    account_out,
    assumptions_of,
    dollars,
    equity_point,
    journal,
)
from shadowdesk.api.routers.runs import build_config
from shadowdesk.api.schemas.paper import (
    EquityPointOut,
    EquitySegment,
    PaperAccountCreate,
    PaperAccountCreated,
    PaperAccountOut,
    PaperAccountPatch,
    PaperEquity,
)
from shadowdesk.api.schemas.runs import JournalEntryOut, LedgerPage, PostingOut
from shadowdesk.core.config import RunConfig
from shadowdesk.data.schema import PriceBasis
from shadowdesk.jobs.handlers import LANES
from shadowdesk.paper.models import JournalEntry, PaperAccount
from shadowdesk.paper.scheduler import PAPER_SESSION
from shadowdesk.paper.store import (
    InvalidPaperAccountError,
    PaperAccountNotFoundError,
    validate_paper_config,
)
from shadowdesk.runs.service import RunSetupError
from shadowdesk.runs.store import RunNotFoundError
from shadowdesk.services import Services

router = APIRouter(prefix="/paper-accounts", tags=["paper"])


def _invalid(field: str, message: str) -> RequestValidationError:
    return RequestValidationError([{"loc": ("body", field), "msg": message, "type": "value_error"}])


def get_account(services: Services, account_id: str) -> PaperAccount:
    try:
        return services.paper.get_account(account_id)
    except PaperAccountNotFoundError as exc:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, detail=f"unknown paper account {account_id}"
        ) from exc


def _source_config(services: Services, body: PaperAccountCreate) -> tuple[RunConfig, str | None]:
    if (body.run_id is None) == (body.config is None):
        raise _invalid("run_id", "give exactly one of run_id and config")
    if body.config is not None:
        if body.config.engine != "reference":
            raise _invalid("engine", "paper accounts run on the reference engine only")
        if body.price_basis is not None:
            raise _invalid("price_basis", "price_basis applies to run_id only; set it in config")
        return build_config(body.config, services.runs), None
    run_id = cast(str, body.run_id)
    try:
        config = services.runs.store.load(run_id).config
    except RunNotFoundError as exc:
        raise _invalid("run_id", f"unknown run {run_id}") from exc
    # Paper sessions step the reference engine, whichever engine produced the run.
    config = config.model_copy(update={"engine": "reference"})
    if body.price_basis is not None:
        config = config.model_copy(update={"price_basis": PriceBasis(body.price_basis)})
    return config, run_id


@router.get("", operation_id="listPaperAccounts")
def list_accounts(
    services: ServicesDep,
    include_archived: bool = Query(default=False),
) -> list[PaperAccountOut]:
    """Accounts in creation order, with their latest equity."""
    return [
        account_out(services, a)
        for a in services.paper.list_accounts(include_archived=include_archived)
    ]


@router.post(
    "",
    operation_id="createPaperAccount",
    status_code=status.HTTP_201_CREATED,
)
def create_account(
    body: PaperAccountCreate, services: ServicesDep, jobs: JobQueueDep
) -> PaperAccountCreated:
    """Promote to paper. A past inception date queues a backfill job for the missed sessions."""
    source, run_id = _source_config(services, body)
    field = "run_id" if run_id else "config"
    config = source.model_copy(
        update={
            "initial_capital": body.initial_capital,
            "start": body.inception_date,
            "end": max(source.end, body.inception_date + dt.timedelta(days=1)),
        }
    )
    try:
        prepared = services.runs.prepare(config, screen_data=False)
        resolved = prepared.config
        validate_paper_config(resolved, prepared.calendar)
        account = services.paper.create_account(
            name=body.name,
            config=resolved,
            calendar=prepared.calendar,
            colour=body.colour,
            source_run_id=run_id,
            inception_date=body.inception_date,
        )
    except RunSetupError as exc:
        raise _invalid(field, exc.message) from exc
    except InvalidPaperAccountError as exc:
        raise _invalid(field, str(exc)) from exc
    job_id: str | None = None
    today = services.paper_sessions.clock().date()
    if body.inception_date < today:
        payload: dict[str, Any] = {"mode": "run_today", "accounts": [account.id]}
        job = jobs.submit(
            PAPER_SESSION,
            f"Backfill {account.name} from {body.inception_date}"[:200],
            payload,
            LANES[PAPER_SESSION],
        )
        job_id = job.id
    return PaperAccountCreated(account=account_out(services, account, []), job_id=job_id)


@router.get("/{account_id}", operation_id="getPaperAccount")
def get_paper_account(account_id: str, services: ServicesDep) -> PaperAccountOut:
    return account_out(services, get_account(services, account_id))


@router.patch("/{account_id}", operation_id="updatePaperAccount")
def update_account(
    account_id: str, body: PaperAccountPatch, services: ServicesDep
) -> PaperAccountOut:
    """Rename or recolour. The configuration and the journal never change."""
    account = get_account(services, account_id)
    try:
        account = services.paper.rename_account(account.id, name=body.name, colour=body.colour)
    except InvalidPaperAccountError as exc:
        raise _invalid("name", str(exc)) from exc
    return account_out(services, account)


@router.delete("/{account_id}", operation_id="archivePaperAccount")
def archive_account(account_id: str, services: ServicesDep) -> PaperAccountOut:
    """Stop the account. It is archived, never deleted: its journal stays readable."""
    get_account(services, account_id)
    return account_out(services, services.paper.archive_account(account_id))


def _segments(points: list[EquityPointOut]) -> list[EquitySegment]:
    out: list[EquitySegment] = []
    for point in points:
        kind: Literal["backfill", "live"] = "backfill" if point.backfilled else "live"
        if out and out[-1].kind == kind:
            out[-1].end = point.session
            out[-1].sessions += 1
        else:
            out.append(EquitySegment(kind=kind, start=point.session, end=point.session, sessions=1))
    return out


@router.get("/{account_id}/equity", operation_id="getPaperEquity")
def get_equity(account_id: str, services: ServicesDep) -> PaperEquity:
    """Equity at every journaled close, marked backfilled or live."""
    account = get_account(services, account_id)
    points = [equity_point(e) for e in journal(services, account)]
    return PaperEquity(
        account_id=account.id,
        initial_capital=dollars(account.initial_capital_cents),
        points=points,
        segments=_segments(points),
        assumptions=assumptions_of(services, account),
    )


def _ledger_entries(entries: list[JournalEntry]) -> list[JournalEntryOut]:
    out: list[JournalEntryOut] = []
    for entry in entries:
        for raw in entry.metrics.get("ledger_entries", []):
            out.append(
                JournalEntryOut(
                    entry_id=int(raw["entry_id"]),
                    session=dt.date.fromisoformat(raw["session"]),
                    memo=str(raw["memo"]),
                    postings=[
                        PostingOut(
                            account=p["account"],
                            debit=dollars(max(p["amount"], 0)),
                            credit=dollars(max(-p["amount"], 0)),
                        )
                        for p in raw["postings"]
                    ],
                )
            )
    return out


@router.get("/{account_id}/ledger", operation_id="getPaperLedger")
def get_ledger(
    account_id: str,
    services: ServicesDep,
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> LedgerPage:
    """Double-entry lines the sessions posted, in posting order, paged."""
    account = get_account(services, account_id)
    entries = _ledger_entries(journal(services, account))
    return LedgerPage(total=len(entries), entries=entries[offset : offset + limit])
