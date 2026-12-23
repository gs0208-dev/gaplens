from datetime import datetime

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ai.models import LlmCall


async def purge_llm_calls(
    session_factory: async_sessionmaker[AsyncSession], *, before: datetime
) -> int:
    """A system job, so it is not scoped to an owner and returns only a count."""
    async with session_factory() as session:
        result = await session.execute(
            delete(LlmCall).where(LlmCall.created_at < before).returning(LlmCall.id)
        )
        await session.commit()
    return len(result.all())
