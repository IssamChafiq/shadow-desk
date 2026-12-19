"""The paper leaderboard."""

from __future__ import annotations

import datetime as dt
from typing import Annotated

from fastapi import APIRouter, Query

from shadowdesk.api.deps import ServicesDep
from shadowdesk.api.paper_views import assumptions_of, dollars, journal
from shadowdesk.api.schemas.paper import Leaderboard, LeaderboardRowOut
from shadowdesk.paper.summary import Period, leaderboard

router = APIRouter(prefix="/leaderboard", tags=["paper"])


@router.get("", operation_id="getLeaderboard")
def get_leaderboard(
    services: ServicesDep,
    period: Annotated[
        Period, Query(description="today, month-to-date, year-to-date or inception")
    ] = Period.TODAY,
    as_of: Annotated[dt.date | None, Query(description="Default: today.")] = None,
) -> Leaderboard:
    """Active accounts ranked by return over the period, best first."""
    day = as_of or services.paper_sessions.clock().date()
    accounts = [a for a in services.paper.list_accounts()]
    ranked = leaderboard([(a, journal(services, a)) for a in accounts], period, day)
    by_id = {a.id: a for a in accounts}
    return Leaderboard(
        period=period,
        as_of=day,
        rows=[
            LeaderboardRowOut(
                account_id=r.account_id,
                name=r.name,
                colour=r.colour,
                period=r.period,
                sessions=r.sessions,
                start_equity=dollars(r.start_equity_cents),
                end_equity=dollars(r.end_equity_cents),
                pnl=dollars(r.pnl_cents),
                return_pct=r.return_pct,
                drawdown=r.drawdown,
                sharpe=r.sharpe,
                as_of=r.as_of,
                assumptions=assumptions_of(services, by_id[r.account_id]),
            )
            for r in ranked
        ],
    )
