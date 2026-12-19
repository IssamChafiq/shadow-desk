"""In-app notifications written by the paper sessions."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, status

from shadowdesk.api.deps import ServicesDep
from shadowdesk.api.schemas.paper import NotificationList, NotificationOut
from shadowdesk.paper.notify import Notification

router = APIRouter(prefix="/notifications", tags=["notifications"])


def _out(n: Notification) -> NotificationOut:
    return NotificationOut(
        id=n.id,
        created_at=n.created_at,
        level=n.level,
        title=n.title,
        body=n.body,
        account_id=n.account_id,
        session=n.session_date,
        read_at=n.read_at,
    )


@router.get("", operation_id="listNotifications")
def list_notifications(
    services: ServicesDep,
    unread_only: bool = False,
    limit: int = Query(default=50, ge=1, le=200),
) -> NotificationList:
    """Newest first, with the count of unread ones."""
    store = services.notifier.notifications
    return NotificationList(
        unread=store.unread_count(),
        items=[_out(n) for n in store.recent(unread_only=unread_only, limit=limit)],
    )


@router.post("/{notification_id}/read", operation_id="markNotificationRead")
def mark_read(notification_id: int, services: ServicesDep) -> NotificationOut:
    """Mark one notification read (repeating it changes nothing)."""
    store = services.notifier.notifications
    if store.get(notification_id) is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, detail=f"unknown notification {notification_id}"
        )
    store.mark_read([notification_id])
    found = store.get(notification_id)
    if found is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, detail=f"unknown notification {notification_id}"
        )
    return _out(found)
