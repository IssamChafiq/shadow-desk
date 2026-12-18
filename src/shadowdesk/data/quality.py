"""Data-quality checks run on every ingest.

Each check returns ``ok``, ``warn`` or ``error`` with a count and a few
examples, so the Data page can show what is wrong and where. Nothing here
modifies data. A symbol with an ``error`` is excluded from runs unless the
user explicitly acknowledges the problem on the run. Every
threshold is a named constant and is documented in ``docs/DATA.md``.
"""

from __future__ import annotations

import datetime as dt
import json
import math
from collections.abc import Callable, Sequence
from enum import StrEnum
from pathlib import Path

import polars as pl
from pydantic import BaseModel, Field

from shadowdesk.data.calendars import sessions_in_range
from shadowdesk.data.schema import ActionType
from shadowdesk.data.store import atomic_write_text

#: A single-day move larger than this, with no corporate action, is suspicious.
EXTREME_RETURN = 0.25
#: This many identical consecutive closes looks like a frozen feed.
STALE_RUN = 3
#: A hole of this many consecutive missing sessions or more is an error, not a warning.
MISSING_RUN_ERROR = 5
#: On a split ex-date, previous close / open must be within this factor of the ratio.
SPLIT_TOLERANCE = 1.35
#: Relative tolerance for OHLC consistency (providers round prices).
OHLC_TOLERANCE = 1e-6
#: Ratios checked for jumps that look like an unrecorded split.
COMMON_SPLIT_RATIOS = (2.0, 3.0, 4.0, 5.0, 7.0, 8.0, 10.0, 15.0, 20.0)
SPLIT_LIKE_TOLERANCE = 0.05
#: Providers whose feed has no corporate actions.
PROVIDERS_WITHOUT_ACTIONS = frozenset({"stooq"})

MAX_EXAMPLES = 10


class CheckStatus(StrEnum):
    OK = "ok"
    WARN = "warn"
    ERROR = "error"


_RANK = {CheckStatus.OK: 0, CheckStatus.WARN: 1, CheckStatus.ERROR: 2}


def worst(statuses: Sequence[CheckStatus]) -> CheckStatus:
    return max(statuses, key=_RANK.__getitem__, default=CheckStatus.OK)


class CheckResult(BaseModel):
    name: str = Field(description="Stable identifier of the check.")
    label: str = Field(description="Human-readable name.")
    status: CheckStatus
    count: int = Field(ge=0, description="Number of offending rows or events.")
    message: str
    examples: list[str] = Field(default_factory=list, description="Up to 10 examples.")


class QualityReport(BaseModel):
    symbol: str
    provider: str
    calendar: str
    checked_at: dt.datetime
    status: CheckStatus
    bars: int
    first_date: dt.date | None
    last_date: dt.date | None
    content_hash: str
    checks: list[CheckResult]


def _result(
    name: str,
    label: str,
    count: int,
    examples: list[str],
    *,
    bad: CheckStatus,
    ok_msg: str,
    bad_msg: str,
) -> CheckResult:
    status = CheckStatus.OK if count == 0 else bad
    return CheckResult(
        name=name,
        label=label,
        status=status,
        count=count,
        message=ok_msg if count == 0 else bad_msg.format(count=count),
        examples=examples[:MAX_EXAMPLES],
    )


# ---------------------------------------------------------------- individual checks


def check_non_session_dates(bars: pl.DataFrame, calendar: str) -> CheckResult:
    """Bars dated on weekends or holidays cannot be real trades."""
    if bars.is_empty():
        return _result(
            "non_session_dates",
            "Bars on non-session dates",
            0,
            [],
            bad=CheckStatus.ERROR,
            ok_msg="No bars",
            bad_msg="",
        )
    dates = bars["session_date"].to_list()
    sessions = set(sessions_in_range(calendar, min(dates), max(dates)))
    bad = sorted({d for d in dates if d not in sessions})
    return _result(
        "non_session_dates",
        "Bars on non-session dates",
        len(bad),
        [d.isoformat() for d in bad],
        bad=CheckStatus.ERROR,
        ok_msg=f"Every bar falls on a {calendar} session.",
        bad_msg="{count} bar(s) dated on a day the exchange was closed.",
    )


def check_duplicate_dates(bars: pl.DataFrame) -> CheckResult:
    dupes = bars.group_by("session_date").len().filter(pl.col("len") > 1).sort("session_date")
    return _result(
        "duplicate_dates",
        "Duplicate dates",
        dupes.height,
        [d.isoformat() for d in dupes["session_date"].to_list()],
        bad=CheckStatus.ERROR,
        ok_msg="One bar per session.",
        bad_msg="{count} session(s) have more than one bar.",
    )


def check_missing_sessions(bars: pl.DataFrame, calendar: str) -> CheckResult:
    """Sessions between the first and last bar with no bar.

    A missing day hides a return: the next bar's change then covers two days.
    Short gaps are a warning. A hole of ``MISSING_RUN_ERROR`` sessions or more
    is an error, because returns across it are meaningless.
    """
    name, label = "missing_sessions", "Missing sessions"
    if bars.is_empty():
        return _result(name, label, 0, [], bad=CheckStatus.WARN, ok_msg="No bars", bad_msg="")
    present = set(bars["session_date"].to_list())
    expected = sessions_in_range(calendar, min(present), max(present))
    missing = [d for d in expected if d not in present]
    if not missing:
        return _result(
            name,
            label,
            0,
            [],
            bad=CheckStatus.WARN,
            ok_msg="No session is missing between the first and last bar.",
            bad_msg="",
        )
    longest = run = 0
    for day in expected:
        run = run + 1 if day not in present else 0
        longest = max(longest, run)
    status = CheckStatus.ERROR if longest >= MISSING_RUN_ERROR else CheckStatus.WARN
    return CheckResult(
        name=name,
        label=label,
        status=status,
        count=len(missing),
        message=f"{len(missing)} session(s) missing; longest gap {longest} session(s).",
        examples=[d.isoformat() for d in missing[:MAX_EXAMPLES]],
    )


def check_non_positive_prices(bars: pl.DataFrame) -> CheckResult:
    price = ("open", "high", "low", "close")
    bad = bars.filter(
        pl.any_horizontal(
            pl.col(c).is_null() | pl.col(c).is_nan() | (pl.col(c) <= 0) for c in price
        )
    )
    return _result(
        "non_positive_prices",
        "Missing or non-positive prices",
        bad.height,
        [d.isoformat() for d in bad["session_date"].to_list()],
        bad=CheckStatus.ERROR,
        ok_msg="All prices are positive.",
        bad_msg="{count} bar(s) with a missing, zero or negative price.",
    )


def check_ohlc_consistency(bars: pl.DataFrame) -> CheckResult:
    """The high must be the highest price of the day and the low the lowest."""
    tol = 1.0 + OHLC_TOLERANCE
    bad = bars.filter(
        (pl.col("high") * tol < pl.max_horizontal("open", "close", "low"))
        | (pl.col("low") > pl.min_horizontal("open", "close", "high") * tol)
    )
    return _result(
        "ohlc_inconsistent",
        "High/low inconsistent",
        bad.height,
        [d.isoformat() for d in bad["session_date"].to_list()],
        bad=CheckStatus.ERROR,
        ok_msg="High >= max(open, close) and low <= min(open, close) on every bar.",
        bad_msg="{count} bar(s) where high < max(open, close) or low > min(open, close).",
    )


def check_zero_volume(bars: pl.DataFrame) -> CheckResult:
    bad = bars.filter(pl.col("volume").is_null() | (pl.col("volume") <= 0))
    return _result(
        "zero_volume",
        "Zero volume",
        bad.height,
        [d.isoformat() for d in bad["session_date"].to_list()],
        bad=CheckStatus.WARN,
        ok_msg="Volume is positive on every session.",
        bad_msg="{count} session(s) with zero or missing volume.",
    )


def _with_returns(bars: pl.DataFrame) -> pl.DataFrame:
    return bars.sort("session_date").with_columns(
        pl.col("close").shift(1).alias("prev_close"),
        (pl.col("close") / pl.col("close").shift(1) - 1.0).alias("ret"),
    )


def check_extreme_returns(bars: pl.DataFrame, actions: pl.DataFrame) -> CheckResult:
    """Daily moves above ``EXTREME_RETURN`` on a day with no corporate action.

    These can be real (a crash or a squeeze), so this is a warning. Look at it
    before trusting a backtest that trades through it.
    """
    action_dates = set(actions["ex_date"].to_list())
    rows = (
        _with_returns(bars)
        .filter(pl.col("ret").abs() > EXTREME_RETURN)
        .select("session_date", "ret")
    )
    hits = [(d, r) for d, r in rows.iter_rows() if d not in action_dates]
    return _result(
        "extreme_returns",
        f"Moves over {EXTREME_RETURN:.0%} without an action",
        len(hits),
        [f"{d.isoformat()}: {r:+.1%}" for d, r in hits],
        bad=CheckStatus.WARN,
        ok_msg=f"No unexplained daily move above {EXTREME_RETURN:.0%}.",
        bad_msg="{count} daily move(s) above the threshold with no dividend or split.",
    )


def check_stale_prices(bars: pl.DataFrame) -> CheckResult:
    """Runs of ``STALE_RUN`` or more identical closes suggest a frozen feed."""
    closes = bars.sort("session_date").select("session_date", "close").rows()
    runs: list[str] = []
    i = 0
    while i < len(closes):
        j = i
        while j + 1 < len(closes) and closes[j + 1][1] == closes[i][1]:
            j += 1
        if j - i + 1 >= STALE_RUN:
            runs.append(f"{closes[i][0].isoformat()} to {closes[j][0].isoformat()} ({j - i + 1})")
        i = j + 1
    return _result(
        "stale_prices",
        "Stale prices",
        len(runs),
        runs,
        bad=CheckStatus.WARN,
        ok_msg=f"No run of {STALE_RUN}+ identical closes.",
        bad_msg="{count} run(s) of " + str(STALE_RUN) + "+ identical closes.",
    )


def check_split_consistency(bars: pl.DataFrame, actions: pl.DataFrame) -> CheckResult:
    """Recorded splits must match the raw price jump, and vice versa.

    In raw prices a 4-for-1 split shows as the open falling to about a quarter
    of the previous close. A recorded split with no such jump means the prices
    were already split-adjusted, or the split is wrong. A jump of about a common
    ratio with no recorded split is probably a missing action. Either way,
    adjusted returns across that date would be off by the whole ratio.
    """
    ordered = bars.sort("session_date")
    dates = ordered["session_date"].to_list()
    opens = ordered["open"].to_list()
    closes = ordered["close"].to_list()
    index = {d: i for i, d in enumerate(dates)}
    problems: list[str] = []

    split_dates: set[dt.date] = set()
    for ex_date, value in (
        actions.filter(pl.col("type") == ActionType.SPLIT.value)
        .select("ex_date", "value")
        .iter_rows()
    ):
        split_dates.add(ex_date)
        i = index.get(ex_date)
        if i is None or i == 0:
            continue  # outside the stored range: checked by check_action_dates
        prev_close, today_open = closes[i - 1], opens[i]
        if not _positive(prev_close) or not _positive(today_open) or value <= 0:
            continue
        observed = prev_close / today_open
        if not 1 / SPLIT_TOLERANCE <= observed / value <= SPLIT_TOLERANCE:
            problems.append(
                f"{ex_date.isoformat()}: split {value:g} recorded, price ratio {observed:.3g}"
            )

    for i in range(1, len(dates)):
        if dates[i] in split_dates:
            continue
        prev_close, today_open = closes[i - 1], opens[i]
        if not _positive(prev_close) or not _positive(today_open):
            continue
        observed = prev_close / today_open
        for ratio in COMMON_SPLIT_RATIOS:
            for candidate in (ratio, 1.0 / ratio):
                if abs(observed / candidate - 1.0) <= SPLIT_LIKE_TOLERANCE:
                    problems.append(
                        f"{dates[i].isoformat()}: price ratio {observed:.3g} looks like an "
                        f"unrecorded {candidate:g} split"
                    )
                    break
            else:
                continue
            break

    return _result(
        "split_mismatch",
        "Split mismatches",
        len(problems),
        problems,
        bad=CheckStatus.ERROR,
        ok_msg="Every recorded split matches the price jump; no split-like jump is unrecorded.",
        bad_msg="{count} split inconsistency(ies).",
    )


def check_dividends(bars: pl.DataFrame, actions: pl.DataFrame) -> CheckResult:
    """A dividend must be positive and smaller than the previous close."""
    ordered = bars.sort("session_date")
    dates = ordered["session_date"].to_list()
    closes = ordered["close"].to_list()
    problems: list[str] = []
    for ex_date, value in (
        actions.filter(pl.col("type") == ActionType.DIVIDEND.value)
        .select("ex_date", "value")
        .iter_rows()
    ):
        prev = [c for d, c in zip(dates, closes, strict=True) if d < ex_date][-1:]
        if value <= 0 or (prev and _positive(prev[0]) and value >= prev[0]):
            problems.append(f"{ex_date.isoformat()}: dividend {value:g}")
    return _result(
        "invalid_dividends",
        "Invalid dividends",
        len(problems),
        problems,
        bad=CheckStatus.ERROR,
        ok_msg="Every dividend is positive and below the previous close.",
        bad_msg="{count} dividend(s) that cannot be right.",
    )


def check_action_dates(bars: pl.DataFrame, actions: pl.DataFrame, calendar: str) -> CheckResult:
    """Corporate actions should fall on sessions inside the stored history."""
    if actions.is_empty() or bars.is_empty():
        return _result(
            "action_dates",
            "Action dates",
            0,
            [],
            bad=CheckStatus.WARN,
            ok_msg="No corporate action to check.",
            bad_msg="",
        )
    first, last = bars["session_date"].min(), bars["session_date"].max()
    present = set(bars["session_date"].to_list())
    bad: list[str] = []
    for ex_date, kind in actions.select("ex_date", "type").iter_rows():
        in_range = (
            isinstance(first, dt.date) and isinstance(last, dt.date) and first < ex_date <= last
        )
        if in_range and ex_date not in present:
            bad.append(f"{ex_date.isoformat()}: {kind} on a date with no bar")
    return _result(
        "action_dates",
        "Action dates",
        len(bad),
        bad,
        bad=CheckStatus.WARN,
        ok_msg="Every corporate action falls on a stored session.",
        bad_msg="{count} action(s) dated on a day without a bar.",
    )


def check_provider_limits(provider: str) -> CheckResult:
    if provider in PROVIDERS_WITHOUT_ACTIONS:
        return CheckResult(
            name="provider_limits",
            label="Provider limitations",
            status=CheckStatus.WARN,
            count=1,
            message=f"{provider} supplies no dividends or splits: the adjusted basis "
            "cannot include them.",
            examples=[],
        )
    return CheckResult(
        name="provider_limits",
        label="Provider limitations",
        status=CheckStatus.OK,
        count=0,
        message=f"{provider} supplies bars and corporate actions.",
        examples=[],
    )


def _positive(value: float | None) -> bool:
    return value is not None and not math.isnan(value) and value > 0


# ---------------------------------------------------------------- report

CHECKS: tuple[str, ...] = (
    "non_session_dates",
    "duplicate_dates",
    "missing_sessions",
    "non_positive_prices",
    "ohlc_inconsistent",
    "zero_volume",
    "extreme_returns",
    "stale_prices",
    "split_mismatch",
    "invalid_dividends",
    "action_dates",
    "provider_limits",
)


def run_checks(
    *,
    symbol: str,
    provider: str,
    calendar: str,
    bars: pl.DataFrame,
    actions: pl.DataFrame,
    content_hash: str,
    now: dt.datetime,
) -> QualityReport:
    """Run every check on raw bars and actions; never mutates them."""
    checks = [
        check_non_session_dates(bars, calendar),
        check_duplicate_dates(bars),
        check_missing_sessions(bars, calendar),
        check_non_positive_prices(bars),
        check_ohlc_consistency(bars),
        check_zero_volume(bars),
        check_extreme_returns(bars, actions),
        check_stale_prices(bars),
        check_split_consistency(bars, actions),
        check_dividends(bars, actions),
        check_action_dates(bars, actions, calendar),
        check_provider_limits(provider),
    ]
    first = bars["session_date"].min() if not bars.is_empty() else None
    last = bars["session_date"].max() if not bars.is_empty() else None
    return QualityReport(
        symbol=symbol,
        provider=provider,
        calendar=calendar,
        checked_at=now,
        status=worst([c.status for c in checks]),
        bars=bars.height,
        first_date=first if isinstance(first, dt.date) else None,
        last_date=last if isinstance(last, dt.date) else None,
        content_hash=content_hash,
        checks=checks,
    )


class QualityRepository:
    """Persists the latest report per symbol next to the data it describes."""

    def __init__(self, path_for: Callable[[str], Path], root: Path) -> None:
        self._path_for = path_for
        self._root = root

    def save(self, report: QualityReport) -> None:
        atomic_write_text(report.model_dump_json(indent=2), self._path_for(report.symbol))

    def load(self, symbol: str) -> QualityReport | None:
        path = self._path_for(symbol)
        if not path.is_file():
            return None
        return QualityReport.model_validate_json(path.read_text(encoding="utf-8"))

    def load_all(self) -> list[QualityReport]:
        reports = []
        for path in sorted(self._root.glob("symbol=*/report.json")):
            reports.append(QualityReport.model_validate(json.loads(path.read_text("utf-8"))))
        return reports
