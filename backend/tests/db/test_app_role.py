from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

APP_ROLE_SQL = (Path(__file__).resolve().parents[3] / "infra" / "db" / "app_role.sql").read_text()
API_ROLES = ("anon", "authenticated")


async def run_script(engine: AsyncEngine) -> None:
    async with engine.connect() as connection:
        raw = await connection.get_raw_connection()
        # asyncpg runs a script of several statements only through its own execute.
        await raw.driver_connection.execute(APP_ROLE_SQL)  # type: ignore[union-attr]


@pytest.fixture
async def app_role_engine(migrated_engine: AsyncEngine) -> AsyncIterator[AsyncEngine]:
    """The migrated test database with the app role applied, and stand-ins for Supabase's API
    roles. Roles belong to the whole server, so they are removed again afterwards."""
    async with migrated_engine.begin() as connection:
        for role in API_ROLES:
            await connection.execute(text(f"CREATE ROLE {role} NOLOGIN"))
            await connection.execute(text(f"GRANT SELECT ON documents TO {role}"))
    await run_script(migrated_engine)
    yield migrated_engine
    async with migrated_engine.begin() as connection:
        for role in ("gaplens_app", *API_ROLES):
            await connection.execute(text(f"DROP OWNED BY {role}"))
            await connection.execute(text(f"DROP ROLE {role}"))


async def as_app(engine: AsyncEngine, *statements: str) -> None:
    """Run statements as the app role, in a transaction that is rolled back."""
    async with engine.connect() as connection:
        transaction = await connection.begin()
        await connection.execute(text("SET LOCAL ROLE gaplens_app"))
        try:
            for statement in statements:
                await connection.execute(text(statement))
        finally:
            await transaction.rollback()


async def test_the_app_role_can_read_and_write_user_data(app_role_engine: AsyncEngine) -> None:
    await as_app(
        app_role_engine,
        "INSERT INTO users (id, email, password_hash) "
        "VALUES ('00000000-0000-0000-0000-000000000001', 'a@example.com', 'x')",
        "INSERT INTO documents (owner_id, title, filename, mime_type, size_bytes, sha256, status) "
        "VALUES ('00000000-0000-0000-0000-000000000001', 't', 'f.txt', 'text/plain', 1, "
        "repeat('a', 64), 'ready')",
        "UPDATE documents SET title = 'u'",
        "SELECT id FROM documents",
        "DELETE FROM documents",
        "INSERT INTO audit_events (action) VALUES ('auth.login')",
        "SELECT id FROM audit_events",
        "SELECT version_num FROM alembic_version",
    )


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE audit_events SET action = 'x'",
        "DELETE FROM audit_events",
        "TRUNCATE audit_events",
        "UPDATE alembic_version SET version_num = 'x'",
        "DELETE FROM alembic_version",
        "CREATE TABLE extra (id int)",
    ],
)
async def test_the_app_role_cannot_rewrite_audit_rows_or_the_schema(
    app_role_engine: AsyncEngine, statement: str
) -> None:
    with pytest.raises(DBAPIError, match="permission denied"):
        await as_app(app_role_engine, statement)


async def test_the_api_roles_lose_access_to_the_tables(app_role_engine: AsyncEngine) -> None:
    async with app_role_engine.connect() as connection:
        result = await connection.execute(
            text(
                "SELECT grantee FROM information_schema.role_table_grants "
                "WHERE table_schema = 'public' AND grantee IN ('anon', 'authenticated')"
            )
        )
        assert result.all() == []


async def test_the_script_can_run_again(app_role_engine: AsyncEngine) -> None:
    await run_script(app_role_engine)

    await as_app(app_role_engine, "SELECT id FROM documents")
