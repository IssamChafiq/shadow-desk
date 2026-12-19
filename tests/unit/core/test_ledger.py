from __future__ import annotations

import datetime as dt

import pytest

from shadowdesk.core.ledger import (
    CAPITAL,
    CASH,
    FEES,
    POSITIONS_MTM,
    Ledger,
    ReconciliationError,
    UnbalancedEntryError,
    is_asset,
    position_account,
)

D = dt.date(2024, 1, 2)


def test_entries_must_balance() -> None:
    ledger = Ledger()
    with pytest.raises(UnbalancedEntryError, match="off by 1 cents"):
        ledger.post(D, "bad", [(CASH, 100), (CAPITAL, -99)])
    assert len(ledger) == 0


def test_balances_trial_balance_and_assets() -> None:
    ledger = Ledger()
    ledger.post(D, "capital", [(CASH, 1_000_000), (CAPITAL, -1_000_000)])
    ledger.post(D, "fee", [(FEES, 495), (CASH, -495), ("unused", 0)])
    assert ledger.balance(CASH) == 999_505
    assert ledger.trial_balance() == (1_000_000, 1_000_000)
    assert ledger.journal_totals() == (1_000_495, 1_000_495)
    assert ledger.assets() == 999_505
    entry = ledger.entries[-1]
    assert [p.account for p in entry.postings] == [FEES, CASH]  # zero line dropped
    assert (entry.postings[0].debit, entry.postings[1].credit) == (495, 495)
    ledger.check(999_505)
    with pytest.raises(ReconciliationError, match="assets"):
        ledger.check(999_504)


def test_empty_entry_is_not_recorded_and_asset_accounts() -> None:
    ledger = Ledger()
    ledger.post(D, "nothing", [(CASH, 0)])
    assert len(ledger) == 0
    assert is_asset(CASH) and is_asset(POSITIONS_MTM) and is_asset(position_account("FAKEA"))
    assert not is_asset(FEES) and not is_asset(CAPITAL)
