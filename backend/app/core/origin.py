import hmac
import logging

from starlette.datastructures import Headers
from starlette.requests import Request
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.errors import problem_response

logger = logging.getLogger(__name__)

ORIGIN_SECRET_HEADER = "x-origin-secret"  # noqa: S105 - a header name, not a secret


class OriginCheckMiddleware:
    """Accepts API requests only from the frontend host, which adds a shared secret (ADR-059).

    That host overwrites X-Forwarded-For with the real client address, so once the secret
    matches, its first entry is the client. Without the check anyone calling the backend
    directly could pick their own address and slip past the per-IP rate limits.
    """

    def __init__(self, app: ASGIApp, *, prefix: str, secret: str) -> None:
        self.app = app
        self.prefix = prefix
        self.secret = secret.encode()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope["path"].startswith(self.prefix):
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        presented = headers.get(ORIGIN_SECRET_HEADER, "").encode()
        if not hmac.compare_digest(presented, self.secret):
            logger.warning("request without a valid origin secret path=%s", scope["path"])
            response = problem_response(
                Request(scope),
                status_code=404,
                code="not_found",
                title="Not found",
                detail="The requested resource was not found.",
            )
            await response(scope, receive, send)
            return
        client = _first_forwarded_address(headers.get("x-forwarded-for"))
        if client is not None:
            scope = {**scope, "client": (client, 0)}
        await self.app(scope, receive, send)


def _first_forwarded_address(value: str | None) -> str | None:
    if not value:
        return None
    first = value.split(",")[0].strip()
    return first or None
