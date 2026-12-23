import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import delete, insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.audit.models import AuditEvent


async def add_audit_event(
    session: AsyncSession,
    *,
    action: str,
    actor_id: uuid.UUID | None,
    resource_type: str | None,
    resource_id: uuid.UUID | None,
    ip: str | None,
    request_id: str | None,
    event_metadata: dict[str, Any],
) -> None:
    await session.execute(
        insert(AuditEvent).values(
            action=action,
            actor_id=actor_id,
            resource_type=resource_type,
            resource_id=resource_id,
            ip=ip,
            request_id=request_id,
            event_metadata=event_metadata,
        )
    )


async def purge_audit_events(session: AsyncSession, *, before: datetime) -> int:
    """A system job, so it is not scoped to an owner and returns only a count."""
    result = await session.execute(
        delete(AuditEvent).where(AuditEvent.created_at < before).returning(AuditEvent.id)
    )
    return len(result.all())
