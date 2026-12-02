from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.errors import DomainError, FileTooLarge, RequestTooLarge, problem_response

# Multipart framing (boundaries, headers, the title field) adds a little to the file itself.
MULTIPART_OVERHEAD_BYTES = 64 * 1024


class BodySizeLimitMiddleware:
    """Refuses a request body over its limit, from Content-Length before the body is read, and
    by counting the bytes that arrive when a client streams without Content-Length.

    Starlette reads and spools a whole multipart body before the route runs, so a check in the
    route would come too late. The upload path has its own, larger limit.
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        prefix: str,
        max_bytes: int,
        upload_path: str,
        upload_max_bytes: int,
    ) -> None:
        self.app = app
        self.prefix = prefix
        self.max_bytes = max_bytes
        self.upload_path = upload_path
        self.upload_max_bytes = upload_max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope["path"].startswith(self.prefix):
            await self.app(scope, receive, send)
            return
        is_upload = scope["method"] == "POST" and scope["path"] == self.upload_path
        limit = self.upload_max_bytes if is_upload else self.max_bytes
        error: DomainError = FileTooLarge() if is_upload else RequestTooLarge()

        declared = _declared_length(scope)
        if declared is not None and declared > limit:
            await _reject(scope, receive, send, error)
            return

        received = 0
        rejected = False

        async def counting_receive() -> Message:
            nonlocal received, rejected
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit and not rejected:
                    rejected = True
                    await _reject(scope, receive, send, error)
                    # The route sees a disconnected client and stops reading.
                    return {"type": "http.disconnect"}
            return message

        async def guarded_send(message: Message) -> None:
            # After the 413 has gone out, whatever the route answers is dropped.
            if not rejected:
                await send(message)

        await self.app(scope, counting_receive, guarded_send)


async def _reject(scope: Scope, receive: Receive, send: Send, error: DomainError) -> None:
    response = problem_response(
        Request(scope),
        status_code=error.status_code,
        code=error.code,
        title=error.title,
        detail=error.detail,
    )
    await response(scope, receive, send)


def _declared_length(scope: Scope) -> int | None:
    for name, value in scope["headers"]:
        if name == b"content-length":
            try:
                return int(value)
            except ValueError:
                return None
    return None
