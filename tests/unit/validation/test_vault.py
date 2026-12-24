"""The vault rules: its period, what it blocks, the unlock and the log."""

from __future__ import annotations

import datetime as dt

import pytest
from sqlalchemy.exc import DatabaseError

from _support.market import Clock, utc
from shadowdesk.core.config import RunConfig
from shadowdesk.data.schema import PriceBasis
from shadowdesk.db.engine import Database
from shadowdesk.paper.store import PaperStore
from shadowdesk.runs.service import RunSetupError
from shadowdesk.settings import VaultSettings, get_settings
from shadowdesk.settings_service import SettingsService
from shadowdesk.validation.vault import VaultLockedError, VaultService

D = dt.date
NOW = utc(2024, 3, 28, 22)
REASON = "final test"
DAY = dt.timedelta(days=1)


@pytest.fixture
def clock() -> Clock:
    return Clock(NOW)


@pytest.fixture
def automatic(monkeypatch: pytest.MonkeyPatch) -> None:
    """No configured period, so the application picks one."""
    monkeypatch.delenv("SHADOWDESK_VAULT__START")
    monkeypatch.delenv("SHADOWDESK_VAULT__END")
    get_settings.cache_clear()


def _vault(db: Database, clock: Clock) -> VaultService:
    return VaultService(settings=SettingsService(get_settings(), db), db=db, clock=clock)


def _choose(vault: VaultService, start: dt.date, end: dt.date) -> None:
    """Store a period as the user's override, without asking the vault."""
    vault.settings.update({"vault": VaultSettings(start=start, end=end)})


def _account(db: Database, inception: dt.date) -> str:
    config = RunConfig(
        strategy="sma_cross",
        params={"fast": 3, "slow": 8},
        symbols=["FAKEA"],
        start=inception,
        end=inception + 30 * DAY,
        price_basis=PriceBasis.RAW_WITH_ACTIONS,
        benchmark=None,
    )
    return PaperStore(db).create_account(name="Paper", config=config).id


def _period(vault: VaultService) -> tuple[dt.date, dt.date, str]:
    state = vault.state()
    return state.start, state.end, state.source


def _refused(vault: VaultService, start: dt.date | None, end: dt.date | None) -> str:
    with pytest.raises(RunSetupError) as error:
        vault.check_update(VaultSettings(start=start, end=end))
    assert error.value.field == "vault.start"
    return error.value.message


def test_without_settings_or_accounts_the_year_before_today(
    db: Database, clock: Clock, automatic: None
) -> None:
    state = _vault(db, clock).state()
    assert (state.start, state.end, state.source) == (D(2023, 3, 28), D(2024, 3, 27), "today")
    assert state.locked and state.unlocks == []


def test_the_year_before_the_first_paper_account_archived_ones_included(
    db: Database, clock: Clock, automatic: None
) -> None:
    first = _account(db, D(2023, 6, 15))
    _account(db, D(2024, 1, 10))
    PaperStore(db).archive_account(first)
    expected = (D(2022, 6, 15), D(2023, 6, 14), "first_paper_account")
    assert _period(_vault(db, clock)) == expected


def test_a_year_before_a_leap_day_is_28_february(db: Database, automatic: None) -> None:
    vault = _vault(db, Clock(utc(2024, 2, 29, 12)))
    assert _period(vault) == (D(2023, 2, 28), D(2024, 2, 28), "today")


def test_the_settings_win_over_an_account(db: Database, clock: Clock) -> None:
    _account(db, D(2024, 1, 10))
    vault = _vault(db, clock)
    assert _period(vault) == (D(1990, 1, 1), D(1990, 12, 31), "settings")
    _choose(vault, D(2022, 1, 1), D(2022, 6, 30))
    assert _period(vault) == (D(2022, 1, 1), D(2022, 6, 30), "settings")


def test_any_shared_day_is_refused(db: Database, clock: Clock, automatic: None) -> None:
    vault = _vault(db, clock)
    start, end = D(2023, 3, 28), D(2024, 3, 27)
    vault.check(D(2020, 1, 1), start - DAY)
    vault.check(end + DAY, D(2024, 6, 30))
    for first, last in (
        (D(2020, 1, 1), start),
        (end, D(2024, 6, 30)),
        (D(2023, 6, 1), D(2023, 7, 1)),
        (D(2020, 1, 1), D(2025, 1, 1)),
    ):
        with pytest.raises(VaultLockedError) as error:
            vault.check(first, last)
        assert error.value.field == "end"
        assert error.value.message == (
            "2023-03-28 to 2024-03-27 is the vault, kept untouched for a final test. "
            "End the run by 2023-03-27, or unlock the vault in Settings."
        )


def test_unlocking_logs_the_period_and_opens_it(
    db: Database, clock: Clock, automatic: None
) -> None:
    vault = _vault(db, clock)
    assert not vault.post_vault()
    state = vault.unlock(REASON)
    assert not state.locked and vault.post_vault()
    [entry] = state.unlocks
    assert (entry.period_start, entry.period_end) == (state.start, state.end)
    assert entry.unlocked_at == NOW and entry.reason == REASON
    vault.check(D(2020, 1, 1), D(2025, 1, 1))
    assert vault.state() == state


def test_a_second_unlock_is_refused(db: Database, clock: Clock) -> None:
    vault = _vault(db, clock)
    vault.unlock(REASON)
    with pytest.raises(RunSetupError, match="already unlocked") as error:
        vault.unlock("again")
    assert error.value.field == "reason"
    assert len(vault.state().unlocks) == 1


def test_a_new_period_clear_of_the_old_unlock_is_locked_again(db: Database, clock: Clock) -> None:
    vault = _vault(db, clock)
    _choose(vault, D(2023, 1, 1), D(2023, 12, 31))
    vault.unlock("first")
    _choose(vault, D(2025, 1, 1), D(2025, 12, 31))
    assert vault.state().locked and vault.post_vault()
    with pytest.raises(VaultLockedError):
        vault.check(D(2025, 6, 1), D(2025, 7, 1))
    clock.now += dt.timedelta(hours=1)
    assert [u.reason for u in vault.unlock("second").unlocks] == ["second", "first"]


def test_while_locked_the_period_can_grow_but_not_shrink_or_move(
    db: Database, clock: Clock
) -> None:
    vault = _vault(db, clock)
    _choose(vault, D(2023, 1, 1), D(2023, 12, 31))
    for start, end in (
        (D(2023, 1, 1), D(2023, 12, 31)),
        (D(2022, 1, 1), D(2023, 12, 31)),
        (D(2023, 1, 1), D(2024, 12, 31)),
    ):
        vault.check_update(VaultSettings(start=start, end=end))
    for start, end in (
        (D(2023, 1, 2), D(2023, 12, 31)),
        (D(2023, 1, 1), D(2023, 12, 30)),
        (D(2022, 1, 1), D(2022, 12, 31)),
        (D(2024, 1, 1), D(2024, 12, 31)),
    ):
        assert "2023-01-01 to 2023-12-31" in _refused(vault, start, end)


def test_once_unlocked_any_period_is_accepted(db: Database, clock: Clock) -> None:
    vault = _vault(db, clock)
    _choose(vault, D(2023, 1, 1), D(2023, 12, 31))
    vault.unlock(REASON)
    vault.check_update(VaultSettings(start=D(2020, 1, 1), end=D(2020, 1, 2)))
    vault.check_update(VaultSettings())


def test_extending_over_an_old_unlock_is_refused(db: Database, clock: Clock) -> None:
    vault = _vault(db, clock)
    _choose(vault, D(2023, 1, 1), D(2023, 12, 31))
    vault.unlock(REASON)
    _choose(vault, D(2025, 1, 1), D(2025, 12, 31))
    assert "log entry" in _refused(vault, D(2023, 12, 31), D(2025, 12, 31))
    vault.check_update(VaultSettings(start=D(2024, 1, 1), end=D(2025, 12, 31)))


def test_resetting_to_the_automatic_period_follows_the_same_rule(
    db: Database, clock: Clock, automatic: None
) -> None:
    """The automatic period here is 2023-03-28 to 2024-03-27."""
    vault = _vault(db, clock)
    _choose(vault, D(2022, 1, 1), D(2024, 12, 31))
    assert "2023-03-28 to 2024-03-27" in _refused(vault, None, None)
    _choose(vault, D(2023, 6, 1), D(2023, 12, 31))
    vault.check_update(VaultSettings())


@pytest.mark.parametrize(
    "statement", ["UPDATE vault_unlocks SET reason = 'x'", "DELETE FROM vault_unlocks"]
)
def test_raw_sql_cannot_change_or_delete_the_log(
    db: Database, clock: Clock, statement: str
) -> None:
    vault = _vault(db, clock)
    vault.unlock(REASON)
    with pytest.raises(DatabaseError, match="unlock log is immutable"), db.write() as conn:
        conn.exec_driver_sql(statement)
    assert [u.reason for u in vault.state().unlocks] == [REASON]
