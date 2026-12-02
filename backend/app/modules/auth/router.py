from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, require_allowed_origin
from app.core.rate_limit import (
    ACCOUNT_DELETE_LIMIT,
    LOGIN_LIMIT,
    REGISTER_LIMIT,
    limiter,
    user_key,
)
from app.db.session import get_session
from app.modules.auth import service
from app.modules.auth.cookies import clear_refresh_cookie, set_refresh_cookie
from app.modules.auth.schemas import (
    DeleteAccountRequest,
    LoginRequest,
    RegisterRequest,
    TokenResponse,
    UserOut,
    UserResponse,
)

router = APIRouter(prefix="/auth", tags=["auth"])

# The user agent is only stored for the owner's later reference, so a long one is cut short.
MAX_USER_AGENT_LENGTH = 255


def client_details(request: Request) -> tuple[str | None, str | None]:
    """The user agent and IP address to store with a refresh token."""
    user_agent = request.headers.get("user-agent", "")[:MAX_USER_AGENT_LENGTH] or None
    ip = request.client.host if request.client else None
    return user_agent, ip


def token_response(response: Response, result: service.SessionResult) -> TokenResponse:
    """Set the refresh cookie on the response and build the body shared by login and refresh."""
    set_refresh_cookie(response, result.refresh_token, result.refresh_token_max_age)
    return TokenResponse(
        access_token=result.access_token,
        expires_in=result.access_token_expires_in,
        user=UserOut.model_validate(result.user),
    )


# slowapi needs the request argument by this exact name to find the client address.
@router.post("/register", status_code=status.HTTP_201_CREATED)
@limiter.limit(REGISTER_LIMIT)
async def register(
    request: Request,
    body: RegisterRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> UserResponse:
    _, ip = client_details(request)
    user = await service.register_user(session, body.email, body.password, ip=ip)
    return UserResponse(user=UserOut.model_validate(user))


@router.post("/login")
@limiter.limit(LOGIN_LIMIT)
async def login(
    request: Request,
    response: Response,
    body: LoginRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> TokenResponse:
    user_agent, ip = client_details(request)
    result = await service.login(session, body.email, body.password, user_agent=user_agent, ip=ip)
    return token_response(response, result)


# The origin check is a dependency, so it runs before any token is looked at or changed.
@router.post("/refresh", dependencies=[Depends(require_allowed_origin)])
async def refresh(
    request: Request,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_session)],
    refresh_token: Annotated[str | None, Cookie()] = None,
) -> TokenResponse:
    user_agent, ip = client_details(request)
    result = await service.refresh_session(session, refresh_token, user_agent=user_agent, ip=ip)
    return token_response(response, result)


@router.get("/me")
async def me(current_user: CurrentUser) -> UserResponse:
    return UserResponse(user=UserOut.model_validate(current_user))


@router.delete("/me", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit(ACCOUNT_DELETE_LIMIT, key_func=user_key)
async def delete_me(
    request: Request,
    body: DeleteAccountRequest,
    current_user: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> Response:
    _, ip = client_details(request)
    await service.delete_account(session, current_user, body.password, ip=ip)
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    clear_refresh_cookie(response)
    return response


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_allowed_origin)],
)
async def logout(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    refresh_token: Annotated[str | None, Cookie()] = None,
) -> Response:
    _, ip = client_details(request)
    await service.logout(session, refresh_token, ip=ip)
    # The cookie is cleared whatever happened above, so logging out twice is harmless.
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    clear_refresh_cookie(response)
    return response
