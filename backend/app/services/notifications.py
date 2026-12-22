"""Notification service (FCM push, SNS SMS, SES email) persisted in notifications table."""
from typing import Any
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Notification
from app.security import mask_email, mask_phone


async def send_notification(
    db: AsyncSession,
    org_id: str,
    user_id: str | None,
    channel: str,
    event_type: str,
    destination: str,
    payload: dict[str, Any] | None = None,
) -> Notification:
    if channel == "email":
        masked = mask_email(destination)
    elif channel == "sms":
        masked = mask_phone(destination)
    else:
        masked = "device-token"

    notif = Notification(
        org_id=org_id,
        user_id=user_id,
        channel=channel,
        event_type=event_type,
        destination_masked=masked,
        payload=payload or {},
        status="sent_simulated",
    )
    db.add(notif)
    await db.flush()
    return notif
