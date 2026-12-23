import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

import app.main as main_module
import app.retention as retention
from app.main import app
from app.retention import (
    APP_PURGES,
    AUDIT_EVENT_DAYS,
    DELETED_DOCUMENT_DAYS,
    EXPIRED_REFRESH_TOKEN_DAYS,
    LLM_CALL_DAYS,
    purge_expired_data,
    purge_old_audit_events,
)

NOW = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
EXISTING_IDS = {
    table: f"SELECT id FROM {table} WHERE id = ANY(:ids)"  # noqa: S608 - fixed table names
    for table in ("documents", "chat_threads", "refresh_tokens", "llm_calls", "audit_events")
}
MARGIN = timedelta(hours=1)


def just_before(days: int) -> datetime:
    return NOW - timedelta(days=days) - MARGIN


def just_after(days: int) -> datetime:
    return NOW - timedelta(days=days) + MARGIN


async def add_owner(engine: AsyncEngine, email: str = "o@example.com") -> uuid.UUID:
    async with engine.begin() as connection:
        result = await connection.execute(
            text("INSERT INTO users (email, password_hash) VALUES (:email, 'x') RETURNING id"),
            {"email": email},
        )
        return result.scalar_one()


async def add_document(
    engine: AsyncEngine, owner_id: uuid.UUID, *, deleted_at: datetime | None
) -> uuid.UUID:
    async with engine.begin() as connection:
        result = await connection.execute(
            text(
                "INSERT INTO documents (owner_id, title, filename, mime_type, size_bytes, sha256, "
                "status, deleted_at) VALUES (:owner, 't', 'f.txt', 'text/plain', 10, :sha, "
                "'ready', :deleted_at) RETURNING id"
            ),
            {"owner": owner_id, "sha": uuid.uuid4().hex * 2, "deleted_at": deleted_at},
        )
        return result.scalar_one()


async def add_thread_with_message(
    engine: AsyncEngine, document_id: uuid.UUID, owner_id: uuid.UUID
) -> uuid.UUID:
    async with engine.begin() as connection:
        thread_id = (
            await connection.execute(
                text(
                    "INSERT INTO chat_threads (document_id, owner_id) "
                    "VALUES (:document, :owner) RETURNING id"
                ),
                {"document": document_id, "owner": owner_id},
            )
        ).scalar_one()
        await connection.execute(
            text(
                "INSERT INTO chat_messages (thread_id, role, content) VALUES (:thread, 'user', 'q')"
            ),
            {"thread": thread_id},
        )
        return thread_id


async def add_refresh_token(
    engine: AsyncEngine, user_id: uuid.UUID, *, expires_at: datetime
) -> uuid.UUID:
    async with engine.begin() as connection:
        result = await connection.execute(
            text(
                "INSERT INTO refresh_tokens (user_id, family_id, token_hash, expires_at) "
                "VALUES (:user, gen_random_uuid(), :hash, :expires_at) RETURNING id"
            ),
            {"user": user_id, "hash": uuid.uuid4().hex, "expires_at": expires_at},
        )
        return result.scalar_one()


async def add_llm_call(engine: AsyncEngine, *, created_at: datetime) -> uuid.UUID:
    async with engine.begin() as connection:
        result = await connection.execute(
            text(
                "INSERT INTO llm_calls (purpose, model, prompt_version, status, created_at) "
                "VALUES ('chat', 'm', 'v1', 'ok', :created_at) RETURNING id"
            ),
            {"created_at": created_at},
        )
        return result.scalar_one()


async def add_audit_event(engine: AsyncEngine, *, created_at: datetime) -> int:
    async with engine.begin() as connection:
        result = await connection.execute(
            text(
                "INSERT INTO audit_events (action, created_at) "
                "VALUES ('auth.login_failed', :created_at) RETURNING id"
            ),
            {"created_at": created_at},
        )
        return result.scalar_one()


async def existing(
    engine: AsyncEngine, table: str, ids: list[uuid.UUID] | list[int]
) -> set[object]:
    async with engine.connect() as connection:
        result = await connection.execute(text(EXISTING_IDS[table]), {"ids": ids})
        return set(result.scalars().all())


def sessions(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


async def test_purges_documents_deleted_past_the_period_with_their_chats(
    migrated_engine: AsyncEngine,
) -> None:
    owner = await add_owner(migrated_engine)
    old = await add_document(migrated_engine, owner, deleted_at=just_before(DELETED_DOCUMENT_DAYS))
    recent = await add_document(
        migrated_engine, owner, deleted_at=just_after(DELETED_DOCUMENT_DAYS)
    )
    live = await add_document(migrated_engine, owner, deleted_at=None)
    old_thread = await add_thread_with_message(migrated_engine, old, owner)
    live_thread = await add_thread_with_message(migrated_engine, live, owner)

    counts = await purge_expired_data(sessions(migrated_engine), NOW)

    assert counts["deleted_documents"] == 1
    assert await existing(migrated_engine, "documents", [old, recent, live]) == {recent, live}
    assert await existing(migrated_engine, "chat_threads", [old_thread, live_thread]) == {
        live_thread
    }
    async with migrated_engine.connect() as connection:
        thread_ids = (
            await connection.execute(text("SELECT thread_id FROM chat_messages"))
        ).scalars()
        assert set(thread_ids) == {live_thread}


async def test_purges_refresh_tokens_a_week_after_expiry(migrated_engine: AsyncEngine) -> None:
    first = await add_owner(migrated_engine)
    second = await add_owner(migrated_engine, "p@example.com")
    old = await add_refresh_token(
        migrated_engine, first, expires_at=just_before(EXPIRED_REFRESH_TOKEN_DAYS)
    )
    recent = await add_refresh_token(
        migrated_engine, first, expires_at=just_after(EXPIRED_REFRESH_TOKEN_DAYS)
    )
    other_owner_old = await add_refresh_token(
        migrated_engine, second, expires_at=just_before(EXPIRED_REFRESH_TOKEN_DAYS)
    )
    live = await add_refresh_token(migrated_engine, second, expires_at=NOW + timedelta(days=1))

    counts = await purge_expired_data(sessions(migrated_engine), NOW)

    assert counts["expired_refresh_tokens"] == 2
    remaining = await existing(
        migrated_engine, "refresh_tokens", [old, recent, other_owner_old, live]
    )
    assert remaining == {recent, live}


async def test_purges_llm_calls_past_the_period(migrated_engine: AsyncEngine) -> None:
    old = await add_llm_call(migrated_engine, created_at=just_before(LLM_CALL_DAYS))
    recent = await add_llm_call(migrated_engine, created_at=just_after(LLM_CALL_DAYS))

    counts = await purge_expired_data(sessions(migrated_engine), NOW)

    assert counts["llm_calls"] == 1
    assert await existing(migrated_engine, "llm_calls", [old, recent]) == {recent}


async def test_the_daily_job_leaves_audit_events_alone(migrated_engine: AsyncEngine) -> None:
    very_old = await add_audit_event(migrated_engine, created_at=just_before(AUDIT_EVENT_DAYS))

    await purge_expired_data(sessions(migrated_engine), NOW)

    assert await existing(migrated_engine, "audit_events", [very_old]) == {very_old}


async def test_a_failing_purge_does_not_skip_the_others(
    migrated_engine: AsyncEngine, caplog: pytest.LogCaptureFixture
) -> None:
    async def failing_purge(*args: object, **kwargs: object) -> int:
        raise ConnectionError("secret detail")

    old_call = await add_llm_call(migrated_engine, created_at=just_before(LLM_CALL_DAYS))
    purges = (("deleted_documents", failing_purge, DELETED_DOCUMENT_DAYS), APP_PURGES[2])

    counts = await purge_expired_data(sessions(migrated_engine), NOW, purges)

    assert counts == {"llm_calls": 1}
    assert await existing(migrated_engine, "llm_calls", [old_call]) == set()
    assert "name=deleted_documents error_type=ConnectionError" in caplog.text
    assert "secret detail" not in caplog.text


async def test_the_audit_command_purges_events_older_than_a_year(
    migrated_engine: AsyncEngine,
) -> None:
    old = await add_audit_event(migrated_engine, created_at=just_before(AUDIT_EVENT_DAYS))
    recent = await add_audit_event(migrated_engine, created_at=just_after(AUDIT_EVENT_DAYS))

    count = await purge_old_audit_events(sessions(migrated_engine), NOW)

    assert count == 1
    assert await existing(migrated_engine, "audit_events", [old, recent]) == {recent}


def test_the_audit_command_prints_only_a_count(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def fake_run() -> int:
        return 3

    monkeypatch.setattr(retention, "_run_audit_command", fake_run)

    assert retention.main(["audit"]) == 0
    assert capsys.readouterr().out == "deleted audit events: 3\n"


def test_the_audit_command_rejects_other_arguments(capsys: pytest.CaptureFixture[str]) -> None:
    assert retention.main([]) == 2
    assert "usage" in capsys.readouterr().err


async def test_the_retention_task_stops_with_the_app(
    migrated_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(main_module, "SessionFactory", sessions(migrated_engine))

    async with app.router.lifespan_context(app):
        assert any("run_retention" in repr(task) for task in asyncio.all_tasks())

    assert not any("run_retention" in repr(task) for task in asyncio.all_tasks())
