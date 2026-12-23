from httpx import ASGITransport, AsyncClient, Response
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.origin import OriginCheckMiddleware
from app.main import app
from tests.api.helpers import LOGIN_URL, WRONG_PHRASE, Account, credentials, stored_refresh_tokens

SECRET = "s" * 40
# The frontend host's own address: the same for every user behind it.
PROXY_ADDRESS = ("10.0.0.1", 1234)


async def login_via_proxy(client_ip: str, email: str, phrase: str) -> Response:
    """A login as it arrives from the frontend host: one connecting address, the client's own
    address in X-Forwarded-For."""
    checked = OriginCheckMiddleware(app, prefix="/api/v1", secret=SECRET)
    transport = ASGITransport(app=checked, client=PROXY_ADDRESS)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.post(
            LOGIN_URL,
            json=credentials(email, phrase),
            headers={"x-origin-secret": SECRET, "x-forwarded-for": client_ip},
        )


async def test_the_login_limit_counts_each_forwarded_client_separately(
    api_client: AsyncClient,
) -> None:
    first_client = [
        await login_via_proxy("203.0.113.1", f"user{n}@example.com", WRONG_PHRASE) for n in range(6)
    ]
    second_client = await login_via_proxy("203.0.113.2", "other@example.com", WRONG_PHRASE)

    assert [response.status_code for response in first_client] == [401] * 5 + [429]
    assert second_client.status_code == 401


async def test_a_login_records_the_forwarded_client_address(
    api_client: AsyncClient, account: Account, migrated_engine: AsyncEngine
) -> None:
    response = await login_via_proxy("203.0.113.9", account.email, account.phrase)

    assert response.status_code == 200
    (row,) = await stored_refresh_tokens(migrated_engine)
    assert str(row.ip) == "203.0.113.9"
