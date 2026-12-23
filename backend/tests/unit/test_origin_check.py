import logging

import pytest
from fastapi import FastAPI, Request
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr, ValidationError

from app.core.config import Settings, get_settings
from app.core.origin import OriginCheckMiddleware
from app.core.request_id import RequestIdMiddleware
from app.main import create_app

SECRET = "s" * 40


def make_app() -> FastAPI:
    app = FastAPI()

    @app.get("/api/v1/whoami")
    async def whoami(request: Request) -> dict[str, str | None]:
        return {"client": request.client.host if request.client else None}

    @app.get("/health/live")
    async def live() -> dict[str, str]:
        return {"status": "ok"}

    app.add_middleware(OriginCheckMiddleware, prefix="/api/v1", secret=SECRET)
    app.add_middleware(RequestIdMiddleware)
    return app


def client_for(app: FastAPI) -> AsyncClient:
    transport = ASGITransport(app=app, client=("10.9.9.9", 1234))
    return AsyncClient(transport=transport, base_url="http://test")


async def test_the_right_secret_passes_and_the_first_forwarded_address_is_the_client() -> None:
    async with client_for(make_app()) as client:
        response = await client.get(
            "/api/v1/whoami",
            headers={"x-origin-secret": SECRET, "x-forwarded-for": "203.0.113.7, 10.0.0.1"},
        )

    assert response.status_code == 200
    assert response.json() == {"client": "203.0.113.7"}


async def test_without_a_forwarded_header_the_connecting_address_stays() -> None:
    async with client_for(make_app()) as client:
        response = await client.get("/api/v1/whoami", headers={"x-origin-secret": SECRET})

    assert response.json() == {"client": "10.9.9.9"}


@pytest.mark.parametrize("headers", [{}, {"x-origin-secret": "wrong"}])
async def test_a_missing_or_wrong_secret_is_a_404_with_no_trace_of_the_secret(
    headers: dict[str, str], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING)
    async with client_for(make_app()) as client:
        response = await client.get(
            "/api/v1/whoami", headers={**headers, "x-forwarded-for": "203.0.113.7"}
        )

    assert response.status_code == 404
    problem = response.json()
    assert problem["code"] == "not_found"
    assert problem["request_id"] == response.headers["X-Request-ID"]
    assert "request without a valid origin secret" in caplog.text
    assert "wrong" not in caplog.text
    assert SECRET not in response.text


async def test_health_checks_need_no_secret() -> None:
    async with client_for(make_app()) as client:
        response = await client.get("/health/live")

    assert response.status_code == 200


async def test_the_app_checks_the_origin_only_when_a_secret_is_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with client_for(create_app()) as client:
        open_response = await client.get("/api/v1/whoami")
    monkeypatch.setattr(get_settings(), "origin_secret", SecretStr(SECRET))
    async with client_for(create_app()) as client:
        checked_response = await client.get("/api/v1/whoami")

    # No such route: without the check the router answers its own 404.
    assert open_response.status_code == 404
    assert "code" not in open_response.json()
    assert checked_response.status_code == 404
    assert checked_response.json()["code"] == "not_found"


def test_production_needs_an_origin_secret() -> None:
    with pytest.raises(ValidationError, match="ORIGIN_SECRET"):
        Settings(app_env="production", jwt_secret="x" * 32, origin_secret=None)


def test_a_short_origin_secret_is_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(jwt_secret="x" * 32, origin_secret="s" * 31)


def test_an_empty_origin_secret_means_none_is_set() -> None:
    assert Settings(jwt_secret="x" * 32, origin_secret="").origin_secret is None


def test_production_starts_with_an_origin_secret() -> None:
    settings = Settings(app_env="production", jwt_secret="x" * 32, origin_secret=SECRET)

    assert settings.is_production
