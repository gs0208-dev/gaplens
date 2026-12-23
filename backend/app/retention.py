"""Deletes data past the retention periods in docs/database.md.

The app runs the daily job for documents, refresh tokens and LLM call records. Audit rows are
append-only for the app's database role, so `python -m app.retention audit` removes them and is
run with the owner role.
"""

import asyncio
import logging
import sys
from datetime import UTC, datetime, timedelta
from typing import Protocol

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ai.retention import purge_llm_calls
from app.db.session import SessionFactory, engine
from app.modules.audit.service import purge_audit_events
from app.modules.auth.service import purge_expired_refresh_tokens
from app.modules.documents.service import purge_deleted_documents

logger = logging.getLogger(__name__)


class Purge(Protocol):
    async def __call__(
        self, session_factory: async_sessionmaker[AsyncSession], *, before: datetime
    ) -> int: ...


DELETED_DOCUMENT_DAYS = 30
EXPIRED_REFRESH_TOKEN_DAYS = 7
LLM_CALL_DAYS = 90
AUDIT_EVENT_DAYS = 365

FIRST_RUN_DELAY_SECONDS = 60 * 60
RUN_INTERVAL_SECONDS = 24 * 60 * 60

APP_PURGES: tuple[tuple[str, Purge, int], ...] = (
    ("deleted_documents", purge_deleted_documents, DELETED_DOCUMENT_DAYS),
    ("expired_refresh_tokens", purge_expired_refresh_tokens, EXPIRED_REFRESH_TOKEN_DAYS),
    ("llm_calls", purge_llm_calls, LLM_CALL_DAYS),
)


async def purge_expired_data(
    session_factory: async_sessionmaker[AsyncSession],
    now: datetime,
    purges: tuple[tuple[str, Purge, int], ...] = APP_PURGES,
) -> dict[str, int]:
    """Run each purge in its own transaction, so one failure does not skip the others."""
    counts: dict[str, int] = {}
    for name, purge, days in purges:
        try:
            counts[name] = await purge(session_factory, before=now - timedelta(days=days))
        except Exception as error:
            logger.error("retention purge failed name=%s error_type=%s", name, type(error).__name__)
            continue
        logger.info("retention purge name=%s count=%d", name, counts[name])
    return counts


async def run_retention(session_factory: async_sessionmaker[AsyncSession]) -> None:
    """Purge an hour after start, then daily, until cancelled. Deletes are idempotent, so two
    instances running this at once do no harm."""
    await asyncio.sleep(FIRST_RUN_DELAY_SECONDS)
    while True:
        await purge_expired_data(session_factory, datetime.now(UTC))
        await asyncio.sleep(RUN_INTERVAL_SECONDS)


async def purge_old_audit_events(
    session_factory: async_sessionmaker[AsyncSession], now: datetime
) -> int:
    return await purge_audit_events(session_factory, before=now - timedelta(days=AUDIT_EVENT_DAYS))


async def _run_audit_command() -> int:
    try:
        return await purge_old_audit_events(SessionFactory, datetime.now(UTC))
    finally:
        await engine.dispose()


def main(arguments: list[str]) -> int:
    if arguments != ["audit"]:
        print("usage: python -m app.retention audit", file=sys.stderr)
        return 2
    count = asyncio.run(_run_audit_command())
    print(f"deleted audit events: {count}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
