from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI, UploadFile
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel, ValidationError
from starlette.types import ASGIApp

from app.core.body_limit import BodySizeLimitMiddleware
from app.core.config import Settings
from app.core.errors import register_error_handlers
from app.core.security_headers import SecurityHeadersMiddleware

UPLOAD_PATH = "/api/v1/documents"
JSON_LIMIT = 100
UPLOAD_LIMIT = 1000


class Note(BaseModel):
    text: str


def make_app() -> FastAPI:
    app = FastAPI()

    @app.get("/health/live")
    async def live() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/api/v1/notes")
    async def notes(note: Note) -> dict[str, int]:
        return {"length": len(note.text)}

    @app.post(UPLOAD_PATH)
    async def upload(file: UploadFile) -> dict[str, int]:
        return {"size": len(await file.read())}

    register_error_handlers(app)
    return app


def client_for(app: ASGIApp) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


def limited(app: FastAPI) -> ASGIApp:
    return BodySizeLimitMiddleware(
        app,
        prefix="/api/v1",
        max_bytes=JSON_LIMIT,
        upload_path=UPLOAD_PATH,
        upload_max_bytes=UPLOAD_LIMIT,
    )


async def chunks(data: bytes) -> AsyncIterator[bytes]:
    for start in range(0, len(data), 40):
        yield data[start : start + 40]


async def test_every_response_gets_the_common_headers_and_api_ones_more() -> None:
    async with client_for(SecurityHeadersMiddleware(make_app(), https_only=False)) as client:
        health = await client.get("/health/live")
        api = await client.post("/api/v1/notes", json={"text": "hi"})
        error = await client.post("/api/v1/notes", json={})

    for response in (health, api, error):
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["referrer-policy"] == "no-referrer"
        assert "strict-transport-security" not in response.headers
    assert "cache-control" not in health.headers
    for response in (api, error):
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["content-security-policy"] == (
            "default-src 'none'; frame-ancestors 'none'"
        )


async def test_hsts_only_when_https_only() -> None:
    async with client_for(SecurityHeadersMiddleware(make_app(), https_only=True)) as client:
        response = await client.get("/health/live")
    assert response.headers["strict-transport-security"].startswith("max-age=63072000")


async def test_a_small_json_body_passes_with_or_without_content_length() -> None:
    async with client_for(limited(make_app())) as client:
        declared = await client.post("/api/v1/notes", json={"text": "x" * 20})
        streamed = await client.post(
            "/api/v1/notes",
            content=chunks(b'{"text": "short"}'),
            headers={"content-type": "application/json"},
        )
    assert declared.json() == {"length": 20}
    assert streamed.json() == {"length": 5}


async def test_a_json_body_over_the_cap_is_413_by_header_and_by_count() -> None:
    body = b'{"text": "' + b"x" * 200 + b'"}'
    async with client_for(limited(make_app())) as client:
        declared = await client.post(
            "/api/v1/notes", content=body, headers={"content-type": "application/json"}
        )
        streamed = await client.post(
            "/api/v1/notes", content=chunks(body), headers={"content-type": "application/json"}
        )
    for response in (declared, streamed):
        assert response.status_code == 413
        assert response.json()["code"] == "request_too_large"


async def test_the_upload_path_has_its_own_larger_limit() -> None:
    async with client_for(limited(make_app())) as client:
        small = await client.post(UPLOAD_PATH, files={"file": ("a.txt", b"x" * 500)})
        large = await client.post(UPLOAD_PATH, files={"file": ("a.txt", b"x" * 2000)})
    assert small.json() == {"size": 500}
    assert large.status_code == 413
    assert large.json()["code"] == "file_too_large"


async def test_paths_outside_the_prefix_are_not_limited() -> None:
    async with client_for(limited(make_app())) as client:
        response = await client.get("/health/live")
    assert response.status_code == 200


@pytest.mark.parametrize(
    "origin",
    ["*", "https://*.example.com", "example.com", "https://example.com/app", "ftp://example.com"],
)
def test_cors_origins_must_be_exact(origin: str) -> None:
    with pytest.raises(ValidationError):
        Settings(cors_origins=[origin], jwt_secret="x" * 32)


def test_exact_cors_origins_are_accepted() -> None:
    origins = ["http://localhost:5173", "https://gaplens.example.com"]
    assert Settings(cors_origins=origins, jwt_secret="x" * 32).cors_origins == origins
