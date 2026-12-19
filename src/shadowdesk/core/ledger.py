"""Double-entry ledger, in integer cents.

Every event that changes the account posts a balanced journal entry: the sum
of debits equals the sum of credits. Amounts are signed: positive is a debit,
negative a credit.

Chart of accounts and their normal side:

=========================  ==========  =============================================
account                    normal      meaning
=========================  ==========  =============================================
``capital``                credit      money contributed at the start
``cash``                   debit       cash at the broker (short proceeds included)
``positions:<SYM>``        debit       open position at cost (negative for a short)
``positions_mtm``          debit       fair-value adjustment: market value minus cost
``fees``                   debit       commissions paid (expense)
``slippage``               debit       spread and impact paid versus the reference
``borrow_cost``            debit       fees for borrowing shares sold short
``margin_interest``        debit       interest paid on borrowed cash (negative cash)
``dividends``              credit      dividends received (paid when short)
``interest``               credit      interest earned on cash
``realized_pnl``           credit      gains on closed positions (losses are debits)
``unrealized_pnl``         credit      gains on open positions, marked at the close
=========================  ==========  =============================================

Two identities hold at every session close and are checked by :meth:`Ledger.check`:

* debits equal credits (every entry balances, so the whole book does);
* assets (cash and positions) equal capital plus all income less all expenses,
  and the portfolio's ``cash + sum(quantity x close)`` equals those assets.
"""

from __future__ import annotations

import datetime as dt
import functools
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass

CAPITAL = "capital"
CASH = "cash"
FEES = "fees"
SLIPPAGE = "slippage"
BORROW_COST = "borrow_cost"
MARGIN_INTEREST = "margin_interest"
DIVIDENDS = "dividends"
INTEREST = "interest"
REALIZED_PNL = "realized_pnl"
UNREALIZED_PNL = "unrealized_pnl"
POSITIONS_PREFIX = "positions:"
POSITIONS_MTM = "positions_mtm"


@functools.lru_cache(maxsize=8192)
def position_account(symbol: str) -> str:
    return f"{POSITIONS_PREFIX}{symbol}"


@functools.lru_cache(maxsize=8192)
def is_asset(account: str) -> bool:
    return account in (CASH, POSITIONS_MTM) or account.startswith(POSITIONS_PREFIX)


class UnbalancedEntryError(ValueError):
    """A journal entry whose debits and credits differ."""


class ReconciliationError(AssertionError):
    """The ledger and the portfolio disagree: a bug, never a rounding tolerance."""


@dataclass(frozen=True, slots=True)
class Posting:
    account: str
    amount: int
    """Cents; positive is a debit, negative a credit."""

    @property
    def debit(self) -> int:
        return self.amount if self.amount > 0 else 0

    @property
    def credit(self) -> int:
        return -self.amount if self.amount < 0 else 0


@dataclass(frozen=True, slots=True)
class JournalEntry:
    entry_id: int
    session: dt.date
    memo: str
    postings: tuple[Posting, ...]


@dataclass(frozen=True, slots=True)
class LedgerState:
    """Everything a ledger needs to carry on after a restart, without its entries.

    The balances, the journal totals (every debit and credit ever posted) and the
    number of entries so far are enough to keep posting and checking: the entries
    themselves live in the persisted journal, not in the account snapshot.
    """

    balances: dict[str, int]
    debits: int
    credits: int
    entry_count: int


class Ledger:
    """Append-only journal with running balances."""

    def __init__(self) -> None:
        self._entries: list[JournalEntry] = []
        self._balances: dict[str, int] = {}
        self._assets = 0
        self._debits = 0
        self._credits = 0
        self._offset = 0
        """Entries posted before this ledger was restored (keeps entry ids continuous)."""

    @classmethod
    def from_balances(
        cls, balances: Mapping[str, int], *, debits: int, credits: int, entry_count: int = 0
    ) -> Ledger:
        """Resume a ledger from stored balances, with no entries of its own yet.

        Asset total is recomputed from the balances. New entries get ids after
        ``entry_count``, so a stepped account numbers its journal like a full run.
        """
        ledger = cls()
        ledger._balances = dict(balances)
        ledger._assets = sum(v for a, v in ledger._balances.items() if is_asset(a))
        ledger._debits = debits
        ledger._credits = credits
        ledger._offset = entry_count
        return ledger

    def to_state(self) -> LedgerState:
        """A snapshot that :meth:`from_balances` turns back into an equivalent ledger."""
        return LedgerState(
            balances=dict(self._balances),
            debits=self._debits,
            credits=self._credits,
            entry_count=self._offset + len(self._entries),
        )

    def post(self, session: dt.date, memo: str, lines: Iterable[tuple[str, int]]) -> JournalEntry:
        """Record one balanced entry. Zero lines are dropped; an empty entry is skipped."""
        postings = tuple(Posting(account, amount) for account, amount in lines if amount != 0)
        debits = sum(p.amount for p in postings if p.amount > 0)
        credits = -sum(p.amount for p in postings if p.amount < 0)
        total = debits - credits
        if total != 0:
            detail = ", ".join(f"{p.account} {p.amount:+d}" for p in postings)
            raise UnbalancedEntryError(f"{session} {memo}: off by {total} cents ({detail})")
        entry = JournalEntry(self._offset + len(self._entries) + 1, session, memo, postings)
        if postings:
            self._entries.append(entry)
            self._debits += debits
            self._credits += credits
            for p in postings:
                self._balances[p.account] = self._balances.get(p.account, 0) + p.amount
                if is_asset(p.account):
                    self._assets += p.amount
        return entry

    def balance(self, account: str) -> int:
        """Signed balance in cents (debit positive)."""
        return self._balances.get(account, 0)

    def balances(self) -> dict[str, int]:
        return dict(self._balances)

    @property
    def entries(self) -> list[JournalEntry]:
        return list(self._entries)

    @property
    def entry_count(self) -> int:
        """Entries posted so far, including those before a restore."""
        return self._offset + len(self._entries)

    def entries_since(self, count: int) -> list[JournalEntry]:
        """Entries posted after the first ``count`` (by :attr:`entry_count`)."""
        return self._entries[max(0, count - self._offset) :]

    def __iter__(self) -> Iterator[JournalEntry]:
        return iter(self._entries)

    def __len__(self) -> int:
        return len(self._entries)

    def trial_balance(self) -> tuple[int, int]:
        """Total debit balances and total credit balances, in cents."""
        debits = sum(v for v in self._balances.values() if v > 0)
        credits = -sum(v for v in self._balances.values() if v < 0)
        return debits, credits

    def assets(self) -> int:
        """Cash plus positions at cost plus their mark-to-market adjustments."""
        return self._assets

    def journal_totals(self) -> tuple[int, int]:
        """Sum of every debit and every credit ever posted, in cents."""
        return self._debits, self._credits

    def check(self, expected_equity_cents: int) -> None:
        """Assert both ledger identities; ``expected_equity_cents`` comes from the portfolio."""
        if self._debits != self._credits:
            raise ReconciliationError(
                f"journal off: debits {self._debits} != credits {self._credits}"
            )
        assets = self.assets()
        if assets != expected_equity_cents:
            raise ReconciliationError(
                f"ledger assets {assets} != portfolio equity {expected_equity_cents} (cents)"
            )
