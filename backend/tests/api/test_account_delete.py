import logging
from typing import Any

import pytest
from httpx import AsyncClient, Response
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.api.helpers import (
    DOCUMENTS_URL,
    ME_URL,
    WRONG_PHRASE,
    Account,
    audit_rows,
    auth_headers,
    log_in,
    parse_set_cookie,
    refresh,
    upload,
    user_id,
)
from tests.api.test_document_delete import analyze, create_document
from tests.fakes.llm import FakeLLM

# Every table that holds a user's own rows, with the column that ties a row to its owner.
OWNED_ROWS = {
    "users": "SELECT count(*) FROM users WHERE id = :id",
    "refresh_tokens": "SELECT count(*) FROM refresh_tokens WHERE user_id = :id",
    "documents": "SELECT count(*) FROM documents WHERE owner_id = :id",
    "document_chunks": "SELECT count(*) FROM document_chunks WHERE owner_id = :id",
    "chat_threads": "SELECT count(*) FROM chat_threads WHERE owner_id = :id",
    "chat_messages": (
        "SELECT count(*) FROM chat_messages m JOIN chat_threads t ON t.id = m.thread_id "
        "WHERE t.owner_id = :id"
    ),
    "analyses": "SELECT count(*) FROM analyses WHERE owner_id = :id",
    "findings": (
        "SELECT count(*) FROM findings f JOIN analyses a ON a.id = f.analysis_id "
        "WHERE a.owner_id = :id"
    ),
    "llm_calls": "SELECT count(*) FROM llm_calls WHERE owner_id = :id",
    "audit_events": "SELECT count(*) FROM audit_events WHERE actor_id = :id",
}


async def owned_counts(engine: AsyncEngine, owner: Any) -> dict[str, int]:
    async with engine.connect() as connection:
        return {
            table: (await connection.execute(text(sql), {"id": owner})).scalar_one()
            for table, sql in OWNED_ROWS.items()
        }


async def delete_account(client: AsyncClient, headers: dict[str, str], password: str) -> Response:
    return await client.request("DELETE", ME_URL, headers=headers, json={"password": password})


async def fill_account(client: AsyncClient, headers: dict[str, str], fake_llm: FakeLLM) -> None:
    """One document with chunks, one gap report and one chat thread."""
    document_id = await create_document(client, headers)
    await analyze(client, headers, document_id, fake_llm)
    fake_llm.reply("Team leads approve it.", [1])
    chat = await client.post(
        f"{DOCUMENTS_URL}/{document_id}/chat", headers=headers, json={"question": "Who?"}
    )
    assert chat.status_code == 200


async def test_deleting_the_account_removes_every_row_the_user_owns(
    api_client: AsyncClient,
    account: Account,
    other_account: Account,
    migrated_engine: AsyncEngine,
    fake_llm: FakeLLM,
) -> None:
    headers = await auth_headers(api_client, account)
    other_headers = await auth_headers(api_client, other_account)
    await fill_account(api_client, headers, fake_llm)
    await create_document(api_client, other_headers)
    owner = await user_id(migrated_engine, account.email)
    other = await user_id(migrated_engine, other_account.email)
    before = await owned_counts(migrated_engine, owner)
    assert all(before[table] > 0 for table in OWNED_ROWS)
    other_before = await owned_counts(migrated_engine, other)

    response = await delete_account(api_client, headers, account.phrase)

    assert response.status_code == 204
    assert all(count == 0 for count in (await owned_counts(migrated_engine, owner)).values())
    assert await owned_counts(migrated_engine, other) == other_before


async def test_usage_and_audit_rows_stay_without_the_user_id(
    api_client: AsyncClient,
    headers: dict[str, str],
    account: Account,
    migrated_engine: AsyncEngine,
    fake_llm: FakeLLM,
) -> None:
    await fill_account(api_client, headers, fake_llm)
    owner = await user_id(migrated_engine, account.email)

    await delete_account(api_client, headers, account.phrase)

    async with migrated_engine.connect() as connection:
        calls = await connection.execute(text("SELECT count(*) FROM llm_calls"))
        assert calls.scalar_one() == 2
    deleted = await audit_rows(migrated_engine, "account.delete")
    assert len(deleted) == 1
    assert deleted[0].actor_id is None
    assert deleted[0].resource_type == "user"
    assert deleted[0].resource_id == owner


async def test_a_wrong_password_is_403_and_changes_nothing(
    api_client: AsyncClient,
    headers: dict[str, str],
    account: Account,
    migrated_engine: AsyncEngine,
) -> None:
    await upload(api_client, headers, b"1.1 A rule.", "rule.txt")
    owner = await user_id(migrated_engine, account.email)
    before = await owned_counts(migrated_engine, owner)

    response = await delete_account(api_client, headers, WRONG_PHRASE)

    assert response.status_code == 403
    assert response.json()["code"] == "invalid_password"
    assert "set-cookie" not in response.headers
    assert await owned_counts(migrated_engine, owner) == before
    assert await audit_rows(migrated_engine, "account.delete") == []


async def test_the_old_tokens_stop_working_and_the_cookie_is_cleared(
    api_client: AsyncClient, account: Account
) -> None:
    refresh_token = await log_in(api_client, account)
    headers = await auth_headers(api_client, account)

    response = await delete_account(api_client, headers, account.phrase)

    name, _, attributes = parse_set_cookie(response.headers["set-cookie"])
    assert name == "refresh_token"
    assert {"max-age=0", "path=/api/v1/auth"} <= attributes
    assert (await api_client.get(ME_URL, headers=headers)).status_code == 401
    assert (await refresh(api_client, refresh_token)).status_code == 401


@pytest.mark.parametrize(
    "body",
    [{}, {"password": ""}, {"password": "x" * 129}, {"password": "x", "extra": 1}],
)
async def test_the_body_is_validated(
    api_client: AsyncClient, headers: dict[str, str], body: dict[str, Any]
) -> None:
    response = await api_client.request("DELETE", ME_URL, headers=headers, json=body)
    assert response.status_code == 422


async def test_it_needs_a_valid_access_token(api_client: AsyncClient, account: Account) -> None:
    response = await delete_account(api_client, {}, account.phrase)
    assert response.status_code == 401


async def test_the_sixth_attempt_in_an_hour_is_rate_limited(
    api_client: AsyncClient, headers: dict[str, str]
) -> None:
    statuses = [(await delete_account(api_client, headers, WRONG_PHRASE)).status_code]
    for _ in range(5):
        statuses.append((await delete_account(api_client, headers, WRONG_PHRASE)).status_code)
    assert statuses == [403] * 5 + [429]


async def test_the_password_never_reaches_the_logs(
    api_client: AsyncClient,
    headers: dict[str, str],
    account: Account,
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.DEBUG):
        await delete_account(api_client, headers, WRONG_PHRASE)
        await delete_account(api_client, headers, account.phrase)
    assert WRONG_PHRASE not in caplog.text
    assert account.phrase not in caplog.text
