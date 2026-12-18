"""Every data-quality check, on synthetic series built to trip it."""

from __future__ import annotations

import datetime as dt

import polars as pl

from _support.market import make_actions, make_bars, utc
from shadowdesk.data.quality import (
    CHECKS,
    CheckStatus,
    QualityReport,
    QualityRepository,
    check_action_dates,
    check_dividends,
    check_duplicate_dates,
    check_extreme_returns,
    check_missing_sessions,
    check_non_positive_prices,
    check_non_session_dates,
    check_ohlc_consistency,
    check_provider_limits,
    check_split_consistency,
    check_stale_prices,
    check_zero_volume,
    run_checks,
    worst,
)

D = dt.date
START, END = D(2024, 1, 2), D(2024, 3, 28)


def clean() -> pl.DataFrame:
    return make_bars(START, END)


def set_value(df: pl.DataFrame, day: dt.date, **values: float | int | None) -> pl.DataFrame:
    return df.with_columns(
        [
            pl.when(pl.col("session_date") == day).then(pl.lit(v)).otherwise(pl.col(c)).alias(c)
            for c, v in values.items()
        ]
    )


def test_clean_series_passes_every_check() -> None:
    report = run_checks(
        symbol="FAKEA",
        provider="fakeprov",
        calendar="XNYS",
        bars=clean(),
        actions=make_actions([]),
        content_hash="h",
        now=utc(2024, 4, 1),
    )
    assert report.status is CheckStatus.OK
    assert [c.name for c in report.checks] == list(CHECKS)
    assert all(c.status is CheckStatus.OK for c in report.checks)
    assert report.first_date == START and report.last_date == END


def test_non_session_dates() -> None:
    weekend = clean().head(1).with_columns(pl.lit(D(2024, 1, 6)).alias("session_date"))
    result = check_non_session_dates(pl.concat([clean(), weekend]), "XNYS")
    assert result.status is CheckStatus.ERROR and result.examples == ["2024-01-06"]


def test_duplicate_dates() -> None:
    df = pl.concat([clean(), clean().head(1)])
    result = check_duplicate_dates(df)
    assert result.status is CheckStatus.ERROR and result.count == 1


def test_missing_sessions_short_gap_warns_long_gap_errors() -> None:
    df = clean()
    one_missing = df.filter(pl.col("session_date") != D(2024, 2, 6))
    assert check_missing_sessions(one_missing, "XNYS").status is CheckStatus.WARN
    hole = df.filter(~pl.col("session_date").is_between(D(2024, 2, 5), D(2024, 2, 9)))
    result = check_missing_sessions(hole, "XNYS")
    assert result.status is CheckStatus.ERROR
    assert "longest gap 5" in result.message


def test_non_positive_and_missing_prices() -> None:
    df = set_value(clean(), D(2024, 1, 10), close=0.0)
    df = set_value(df, D(2024, 1, 11), open=None)
    result = check_non_positive_prices(df)
    assert result.status is CheckStatus.ERROR and result.count == 2


def test_ohlc_consistency() -> None:
    df = set_value(clean(), D(2024, 1, 10), high=50.0)
    result = check_ohlc_consistency(df)
    assert result.status is CheckStatus.ERROR and result.examples == ["2024-01-10"]


def test_zero_volume_warns() -> None:
    df = set_value(clean(), D(2024, 1, 10), volume=0)
    assert check_zero_volume(df).status is CheckStatus.WARN


def test_extreme_return_without_action_warns_but_with_action_is_fine() -> None:
    day = D(2024, 2, 1)
    # A lasting 40 % level shift from 2024-02-01 (a one-day spike would also reverse).
    jumped = clean().with_columns(
        [
            pl.when(pl.col("session_date") >= day)
            .then(pl.col(c) * 1.4)
            .otherwise(pl.col(c))
            .alias(c)
            for c in ("open", "high", "low", "close")
        ]
    )
    result = check_extreme_returns(jumped, make_actions([]))
    assert result.status is CheckStatus.WARN
    assert result.examples[0].startswith("2024-02-01: +40.1%")  # 40 % shift on top of 0.1 % drift
    with_action = check_extreme_returns(jumped, make_actions([(day, "dividend", 0.1)]))
    assert with_action.status is CheckStatus.OK


def test_stale_prices() -> None:
    df = clean()
    for day in (D(2024, 1, 10), D(2024, 1, 11), D(2024, 1, 12)):
        df = set_value(df, day, close=123.0, high=200.0, low=1.0)
    result = check_stale_prices(df)
    assert result.status is CheckStatus.WARN
    assert result.examples == ["2024-01-10 to 2024-01-12 (3)"]


def _split_series(ratio_in_prices: float) -> pl.DataFrame:
    """Raw prices that fall by ``ratio_in_prices`` at the open of 2024-02-01."""
    df = clean()
    return df.with_columns(
        [
            pl.when(pl.col("session_date") < D(2024, 2, 1))
            .then(pl.col(c) * ratio_in_prices)
            .otherwise(pl.col(c))
            .alias(c)
            for c in ("open", "high", "low", "close")
        ]
    )


def test_recorded_split_matching_the_price_jump_is_ok() -> None:
    result = check_split_consistency(
        _split_series(4.0), make_actions([(D(2024, 2, 1), "split", 4.0)])
    )
    assert result.status is CheckStatus.OK


def test_recorded_split_without_jump_is_an_error() -> None:
    """Already split-adjusted prices plus a split record would double-adjust."""
    result = check_split_consistency(clean(), make_actions([(D(2024, 2, 1), "split", 4.0)]))
    assert result.status is CheckStatus.ERROR
    assert "split 4 recorded" in result.examples[0]


def test_split_like_jump_without_record_is_an_error() -> None:
    result = check_split_consistency(_split_series(2.0), make_actions([]))
    assert result.status is CheckStatus.ERROR
    assert "unrecorded 2 split" in result.examples[0]


def test_invalid_dividends() -> None:
    df = clean()
    actions = make_actions([(D(2024, 2, 1), "dividend", 500.0), (D(2024, 2, 2), "dividend", -1.0)])
    result = check_dividends(df, actions)
    assert result.status is CheckStatus.ERROR and result.count == 2
    assert (
        check_dividends(df, make_actions([(D(2024, 2, 1), "dividend", 0.5)])).status
        is CheckStatus.OK
    )


def test_action_on_a_day_without_bar_warns() -> None:
    df = clean().filter(pl.col("session_date") != D(2024, 2, 1))
    result = check_action_dates(df, make_actions([(D(2024, 2, 1), "dividend", 0.5)]), "XNYS")
    assert result.status is CheckStatus.WARN


def test_provider_without_actions_warns() -> None:
    assert check_provider_limits("stooq").status is CheckStatus.WARN
    assert check_provider_limits("yfinance").status is CheckStatus.OK


def test_worst_status() -> None:
    assert worst([]) is CheckStatus.OK
    assert worst([CheckStatus.OK, CheckStatus.WARN]) is CheckStatus.WARN
    assert worst([CheckStatus.ERROR, CheckStatus.WARN]) is CheckStatus.ERROR


def test_empty_series_reports_without_crashing() -> None:
    report = run_checks(
        symbol="FAKEA",
        provider="fakeprov",
        calendar="XNYS",
        bars=clean().head(0),
        actions=make_actions([]),
        content_hash="h",
        now=utc(2024, 4, 1),
    )
    assert report.bars == 0 and report.first_date is None


def test_repository_round_trip(tmp_path: object) -> None:
    from pathlib import Path

    root = Path(str(tmp_path)) / "quality"
    repo = QualityRepository(lambda s: root / f"symbol={s}" / "report.json", root)
    report = run_checks(
        symbol="FAKEA",
        provider="fakeprov",
        calendar="XNYS",
        bars=clean(),
        actions=make_actions([]),
        content_hash="h",
        now=utc(2024, 4, 1),
    )
    repo.save(report)
    assert repo.load("FAKEA") == report
    assert repo.load("FAKEB") is None
    assert [r.symbol for r in repo.load_all()] == ["FAKEA"]
    assert isinstance(repo.load_all()[0], QualityReport)
