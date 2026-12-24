"""The daily paper session: from stored bars to one more journal entry.

A paper account is a frozen configuration that advances one real session at a
time. One call of :meth:`PaperSessionService.run_session` does, in order:

1. **Gate**: the session is run only when every symbol of the account has its bar
   for that day. Otherwise the day is ``waiting_for_data`` and nothing is journaled:
   the account never trades on a partial picture.
2. **Resolve**: the strategy and overlays are rebuilt from the frozen config, and
   the panel is loaded only up to the session, so the day holds no future bar.
3. **Step**: the engine state stored at the previous close is restored and the very
   same stepper as the backtest runs one session. The orders it leaves
   pending, with their reasons, are tomorrow's queue.
4. **Record**: an immutable journal entry, then the session status.

Entries are never edited. Running a day that already has an entry is a no-op;
:meth:`recompute` appends a higher revision of that day and flags the later days
as stale, because they were computed from the old state.

Tagging: a session run on its own evening is ``live``. One run later, to catch up
after downtime or before the account existed (inception in the past), is
``backfill`` and ``backfilled``: the journal never passes a replay off as live.
"""

from __future__ import annotations

import datetime as dt
import logging
import math
from collections.abc import Callable
from dataclasses import dataclass

from shadowdesk import __version__
from shadowdesk.core.config import RunConfig
from shadowdesk.core.dataview import MarketPanel
from shadowdesk.data.calendars import last_completed_session, sessions_in_range
from shadowdesk.data.ingest import IngestOutcome
from shadowdesk.data.schema import PriceBasis
from shadowdesk.data.service import DataService
from shadowdesk.engines.base import EngineRequest
from shadowdesk.engines.reference.stepper import EngineState, StepOutcome, Stepper
from shadowdesk.paper.journal import build_payload
from shadowdesk.paper.models import (
    AccountState,
    EntryKind,
    JournalEntry,
    PaperAccount,
    SessionStatus,
)
from shadowdesk.paper.store import PaperStore, canonical_hash, content_hash
from shadowdesk.runs.service import PreparedRun, RunService
from shadowdesk.settings import PROJECT_ROOT
from shadowdesk.versioning import read_git_commit

log = logging.getLogger(__name__)

STALE_AFTER_RECOMPUTE = "stale_after_recompute"
"""Session reason for a day computed from a state that a recompute has since replaced."""

WAITING_PREFIX = "waiting for bars: "
"""Start of the session reason that names the symbols still without a bar."""

Clock = Callable[[], dt.datetime]


def missing_symbols(reason: str | None) -> list[str]:
    """The symbols a waiting (or given-up) session reason names; empty for any other reason.

    The reason may carry a lead-in, as in "gave up after 4 attempts; waiting for bars: X".
    """
    _, _, names = (reason or "").partition(WAITING_PREFIX)
    return [name for name in names.split(", ") if name]


class PaperSessionError(RuntimeError):
    """A session cannot run for a reason that retrying will not fix."""


@dataclass(frozen=True, slots=True)
class SessionResult:
    account_id: str
    session_date: dt.date
    status: SessionStatus
    entry: JournalEntry | None = None
    created: bool = False
    """True when this call appended the entry; False for a no-op on an existing one."""
    missing: tuple[str, ...] = ()
    """Symbols without a bar for the session (``waiting_for_data``)."""
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class _Replay:
    """One stepped session, not yet journaled."""

    panel: MarketPanel
    outcome: StepOutcome
    previous_equity_cents: int
    index: int


def code_version() -> str:
    """The git commit the journal entry was computed by, else the package version."""
    return read_git_commit(PROJECT_ROOT) or __version__


class PaperSessionService:
    def __init__(
        self, *, store: PaperStore, runs: RunService, data: DataService, clock: Clock
    ) -> None:
        self.store = store
        self.runs = runs
        self.data = data
        self.clock = clock

    # ------------------------------------------------------------- resolve

    def prepare(self, account: PaperAccount, through: dt.date) -> PreparedRun:
        """The account's strategy, symbols and calendar, from its frozen config.

        Every configured symbol is kept (``screen_data=False``): an account holds
        the same symbols every day, so missing data makes a session wait rather
        than quietly changing what the account trades.
        """
        config = RunConfig.model_validate(account.config)
        if config.price_basis is not PriceBasis.RAW_WITH_ACTIONS:
            raise PaperSessionError("paper accounts run on raw_with_actions")
        window = config.model_copy(
            update={"start": account.inception_date, "end": max(through, account.inception_date)}
        )
        prepared = self.runs.prepare(window, screen_data=False)
        if prepared.calendar != account.calendar:
            raise PaperSessionError(
                f"account calendar {account.calendar} but its symbols trade on {prepared.calendar}"
            )
        return prepared

    def required_symbols(self, account: PaperAccount, through: dt.date | None = None) -> list[str]:
        day = through or last_completed_session(account.calendar, self.clock())
        return list(self.prepare(account, day).symbols)

    # ------------------------------------------------------------- ingest

    def ingest(self, accounts: list[PaperAccount] | None = None) -> list[IngestOutcome]:
        """Fetch the latest completed bars for every symbol of the active accounts.

        The ingestor also runs the data-quality checks on what it stored.
        A failing symbol is reported in the outcomes, not raised: the gate decides
        whether the account can run without it.
        """
        active = accounts if accounts is not None else self.store.list_accounts()
        symbols: list[str] = []
        for account in active:
            if account.state is not AccountState.ACTIVE:
                continue
            for symbol in self.required_symbols(account):
                if symbol not in symbols:
                    symbols.append(symbol)
        if not symbols:
            return []
        return self.data.ingestor().refresh_many(symbols)

    # ------------------------------------------------------------- one session

    def run_session(
        self, account_id: str, session_date: dt.date, *, now: dt.datetime | None = None
    ) -> SessionResult:
        """Advance the account by ``session_date``; a no-op if that day is already journaled.

        The previous session must be journaled (use :meth:`run_until` to catch up).
        """
        account = self.store.get_account(account_id)
        existing = self.store.latest_entry(account_id, session_date)
        if existing is not None:
            return SessionResult(account_id, session_date, SessionStatus.DONE, existing, False)
        if account.state is not AccountState.ACTIVE:
            raise PaperSessionError(f"account {account_id} is archived")
        try:
            return self._run_new(account, session_date, now or self.clock())
        except PaperSessionError:
            raise
        except Exception as exc:
            log.exception("paper session %s %s failed", account_id, session_date)
            reason = f"{type(exc).__name__}: {exc}"
            self.store.upsert_session(
                account_id, session_date, SessionStatus.FAILED, reason=reason, count_attempt=True
            )
            return SessionResult(account_id, session_date, SessionStatus.FAILED, reason=reason)

    def _run_new(
        self, account: PaperAccount, session_date: dt.date, now: dt.datetime
    ) -> SessionResult:
        replay = self._replay(account, session_date)
        if isinstance(replay, SessionResult):
            return replay
        target = last_completed_session(account.calendar, now)
        backfilled = session_date < account.created_at.date() or session_date != target
        payload = build_payload(
            record=replay.outcome.record,
            state=replay.outcome.state,
            panel=replay.panel,
            index=replay.index,
            kind=EntryKind.BACKFILL if backfilled else EntryKind.LIVE,
            backfilled=backfilled,
            previous_equity_cents=replay.previous_equity_cents,
            initial_capital_cents=account.initial_capital_cents,
            code_version=code_version(),
        )
        entry = self.store.append_entry(account.id, payload)
        self.store.upsert_session(account.id, session_date, SessionStatus.DONE)
        return SessionResult(account.id, session_date, SessionStatus.DONE, entry, True)

    def _replay(self, account: PaperAccount, session_date: dt.date) -> _Replay | SessionResult:
        """Gate, resolve and step one session; a ``SessionResult`` when it must wait."""
        prepared = self.prepare(account, session_date)
        if session_date not in prepared.sessions:
            raise PaperSessionError(f"{session_date} is not a {account.calendar} session")
        missing = [s for s in prepared.symbols if self.data.store.primary_provider(s) is None]
        panel = None
        if not missing:
            # The panel stops at the session: no later bar can reach the strategy.
            panel = self.runs.load_panel(
                prepared.symbols, prepared.calendar, prepared.warmup_start, session_date
            )
            index = len(panel) - 1
            if panel.sessions[index] != session_date:
                raise PaperSessionError(f"panel ends {panel.sessions[index]}, not {session_date}")
            closes = panel.raw["close"][index]
            missing = [
                s for j, s in enumerate(panel.symbols) if not math.isfinite(float(closes[j]))
            ]
        if missing or panel is None:
            reason = WAITING_PREFIX + ", ".join(missing)
            self.store.upsert_session(
                account.id,
                session_date,
                SessionStatus.WAITING_FOR_DATA,
                reason=reason,
                count_attempt=True,
            )
            return SessionResult(
                account.id,
                session_date,
                SessionStatus.WAITING_FOR_DATA,
                missing=tuple(missing),
                reason=reason,
            )

        start_index = panel.session_index(prepared.sessions[0])
        stepper = Stepper(
            EngineRequest(
                panel=panel,
                strategy=prepared.strategy,
                params=prepared.params,
                execution=prepared.config.execution,
                price_basis=PriceBasis.RAW_WITH_ACTIONS,
                initial_capital_cents=account.initial_capital_cents,
                start_index=start_index,
            )
        )
        if index == start_index:
            state = stepper.initial_state().state
            previous_equity = account.initial_capital_cents
        else:
            before = self.store.latest_entry(account.id, panel.sessions[index - 1])
            if before is None:
                raise PaperSessionError(
                    f"{panel.sessions[index - 1]} is not journaled yet: catch up in order"
                )
            state = EngineState.model_validate(before.snapshot)
            previous_equity = int(before.equity["equity_cents"])
        outcome = stepper.step(state, index)
        return _Replay(panel, outcome, previous_equity, index)

    # ------------------------------------------------------------- catch-up

    def run_until(
        self, account_id: str, target: dt.date | None = None, *, now: dt.datetime | None = None
    ) -> list[SessionResult]:
        """Replay, in order, every session without an entry from inception through ``target``.

        Stops at the first session that waits for data or fails, because later
        sessions start from its closing state. Sessions already journaled are
        skipped, so calling this again changes nothing.
        """
        account = self.store.get_account(account_id)
        if account.state is not AccountState.ACTIVE:
            return []
        moment = now or self.clock()
        last = target or last_completed_session(account.calendar, moment)
        days = sessions_in_range(account.calendar, account.inception_date, last)
        done = {
            e.session_date
            for e in self.store.entries_between(account_id, account.inception_date, last)
        }
        results: list[SessionResult] = []
        for day in days:
            if day in done:
                continue
            result = self.run_session(account_id, day, now=moment)
            results.append(result)
            if result.status is not SessionStatus.DONE:
                break
        return results

    def run_all(self, *, now: dt.datetime | None = None) -> dict[str, list[SessionResult]]:
        """Ingest, then bring every active account up to the last completed session."""
        accounts = self.store.list_accounts()
        self.ingest(accounts)
        return {a.id: self.run_until(a.id, now=now) for a in accounts}

    # ------------------------------------------------------------- recompute

    def recompute(self, account_id: str, session_date: dt.date) -> JournalEntry:
        """Replay a journaled day with today's stored data and append the next revision.

        The state before the day is the closing snapshot of the previous session
        (its current revision). Earlier revisions stay readable. If the closing state
        changed, later days are flagged ``stale_after_recompute``: they started from
        the old state and are not rewritten silently.
        """
        account = self.store.get_account(account_id)
        current = self.store.latest_entry(account_id, session_date)
        if current is None:
            raise PaperSessionError(f"{session_date} has no journal entry to recompute")
        replay = self._replay(account, session_date)
        if isinstance(replay, SessionResult):
            raise PaperSessionError(replay.reason or "data missing for the recompute")
        payload = build_payload(
            record=replay.outcome.record,
            state=replay.outcome.state,
            panel=replay.panel,
            index=replay.index,
            kind=EntryKind.RECOMPUTE,
            backfilled=current.backfilled,
            previous_equity_cents=replay.previous_equity_cents,
            initial_capital_cents=account.initial_capital_cents,
            code_version=code_version(),
        )
        # Same content under the old label: only the result matters, not the kind or the note.
        like_current = payload.model_copy(
            update={"kind": current.kind, "data_revision_note": current.data_revision_note}
        )
        changed = (
            content_hash(like_current) != current.content_hash
            or canonical_hash(payload.snapshot) != current.snapshot_hash
        )
        payload = payload.model_copy(
            update={
                "data_revision_note": (
                    f"recomputed after revision {current.revision}: "
                    + ("result changed" if changed else "result identical")
                )
            }
        )
        entry = self.store.append_entry(account_id, payload)
        self.store.upsert_session(account_id, session_date, SessionStatus.DONE)
        if entry.snapshot_hash != current.snapshot_hash:
            for later in self.store.entries_between(
                account_id, session_date + dt.timedelta(days=1), dt.date.max
            ):
                self.store.upsert_session(
                    account_id,
                    later.session_date,
                    SessionStatus.DONE,
                    reason=STALE_AFTER_RECOMPUTE,
                )
        return entry

    def stale_sessions(self, account_id: str) -> list[dt.date]:
        """Journaled days flagged as computed from a state a recompute replaced."""
        account = self.store.get_account(account_id)
        out: list[dt.date] = []
        for entry in self.store.entries_between(account_id, account.inception_date, dt.date.max):
            record = self.store.get_session(account_id, entry.session_date)
            if record is not None and record.reason == STALE_AFTER_RECOMPUTE:
                out.append(entry.session_date)
        return out
