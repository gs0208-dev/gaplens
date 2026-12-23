import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.concurrency import run_in_threadpool

from app.core.config import get_settings
from app.core.errors import RateLimited
from app.core.rate_limit import email_failures
from app.core.security import (
    DUMMY_PASSWORD_HASH,
    create_access_token,
    generate_refresh_token,
    hash_password,
    hash_refresh_token,
    verify_password,
)
from app.modules.audit.service import record_audit_event
from app.modules.auth import audit, repository
from app.modules.auth.errors import (
    EmailAlreadyRegistered,
    InvalidCredentials,
    InvalidPassword,
    InvalidRefreshToken,
)
from app.modules.auth.models import User

EMAIL_UNIQUE_INDEX = "users_email_lower_uidx"


@dataclass(frozen=True)
class SessionResult:
    """What login and refresh both hand back: a new access token and a new refresh token."""

    user: User
    access_token: str
    access_token_expires_in: int
    refresh_token: str
    refresh_token_max_age: int


def _violates_email_index(error: IntegrityError) -> bool:
    # The driver's own exception carries the index name. Matching on message text would break
    # if the database were set to another language.
    cause = error.orig.__cause__ if error.orig is not None else None
    return getattr(cause, "constraint_name", None) == EMAIL_UNIQUE_INDEX


def _login_failure_reason(user: User | None, password_matches: bool) -> str:
    """Why a login failed. It goes in the audit row only, never in a response."""
    if user is None:
        return "unknown_email"
    if not password_matches:
        return "wrong_password"
    return "account_disabled"


async def register_user(
    session: AsyncSession, email: str, password: str, *, ip: str | None
) -> User:
    # Hashing is CPU heavy, so it runs in a worker thread and does not block other requests.
    password_hash = await run_in_threadpool(hash_password, password)
    try:
        user = await repository.create_user(session, email, password_hash)
    except IntegrityError as error:
        # Insert first and let the unique index decide. A "look first" check could let two
        # simultaneous requests for the same email both succeed.
        if not _violates_email_index(error):
            raise
        raise EmailAlreadyRegistered from error
    await record_audit_event(
        session,
        action=audit.REGISTER,
        actor_id=user.id,
        resource_type="user",
        resource_id=user.id,
        ip=ip,
    )
    await session.commit()
    return user


async def login(
    session: AsyncSession,
    email: str,
    password: str,
    *,
    user_agent: str | None,
    ip: str | None,
) -> SessionResult:
    if email_failures.is_blocked(email):
        raise RateLimited(retry_after=email_failures.retry_after(email))

    user = await repository.get_user_by_email(session, email)
    # An unknown email is checked against a dummy hash so it takes as long as a wrong password.
    password_hash = user.password_hash if user is not None else DUMMY_PASSWORD_HASH
    password_matches = await run_in_threadpool(verify_password, password_hash, password)

    if user is None or not password_matches or not user.is_active:
        email_failures.record_failure(email)
        # Every kind of failure does the same work here, one insert and one commit, so the
        # time it takes still does not reveal which kind it was. The commit must come before
        # the error, because raising it rolls the transaction back.
        await record_audit_event(
            session,
            action=audit.LOGIN_FAILED,
            actor_id=user.id if user is not None else None,
            ip=ip,
            metadata={
                "reason": _login_failure_reason(user, password_matches),
                "email_sha256": audit.email_digest(email),
            },
        )
        await session.commit()
        raise InvalidCredentials

    now = datetime.now(UTC)
    # A new family per login. Every token that refresh rotation hands out stays in it.
    result = await _issue_session(
        session, user, family_id=uuid.uuid4(), replaces=None, user_agent=user_agent, ip=ip, now=now
    )
    await repository.mark_login(session, user.id, now)
    await record_audit_event(session, action=audit.LOGIN, actor_id=user.id, ip=ip)
    await session.commit()
    return result


async def refresh_session(
    session: AsyncSession,
    refresh_token: str | None,
    *,
    user_agent: str | None,
    ip: str | None,
) -> SessionResult:
    if not refresh_token:
        raise InvalidRefreshToken

    now = datetime.now(UTC)
    token_hash = hash_refresh_token(refresh_token)
    claimed = await repository.claim_refresh_token(session, token_hash, now)

    if claimed is None:
        # Nothing usable. A token that exists but was already revoked is being presented a
        # second time, which means a copy of it exists somewhere it should not. Revoke the
        # whole login. The commit must come before the error, because the error rolls back.
        reused = await repository.find_revoked_token(session, token_hash)
        if reused is not None:
            await repository.revoke_family(session, reused.family_id, now)
            await record_audit_event(
                session,
                action=audit.REFRESH_REUSE_DETECTED,
                actor_id=reused.user_id,
                resource_type="refresh_token_family",
                resource_id=reused.family_id,
                ip=ip,
            )
            await session.commit()
        raise InvalidRefreshToken

    user = await repository.get_user_by_id(session, claimed.user_id)
    if user is None or not user.is_active:
        await repository.revoke_family(session, claimed.family_id, now)
        await session.commit()
        raise InvalidRefreshToken

    result = await _issue_session(
        session,
        user,
        family_id=claimed.family_id,
        replaces=claimed.id,
        user_agent=user_agent,
        ip=ip,
        now=now,
    )
    await session.commit()
    return result


async def logout(session: AsyncSession, refresh_token: str | None, *, ip: str | None) -> None:
    """End the login that the refresh token belongs to. Quiet if there is nothing to end."""
    if not refresh_token:
        return
    user_id = await repository.revoke_family_of_token(
        session, hash_refresh_token(refresh_token), datetime.now(UTC)
    )
    # Only a logout that really ended a login is recorded, so a repeated one is not.
    if user_id is not None:
        await record_audit_event(session, action=audit.LOGOUT, actor_id=user_id, ip=ip)
    await session.commit()


async def delete_account(
    session: AsyncSession, user: User, password: str, *, ip: str | None
) -> None:
    """Delete the user and everything they own, once the password is confirmed.

    The audit row is written first, in the same transaction, so it exists only if the delete
    happened. Its actor id is then set to null by the delete; the user id stays as resource_id.
    """
    if not await run_in_threadpool(verify_password, user.password_hash, password):
        raise InvalidPassword
    await record_audit_event(
        session,
        action=audit.ACCOUNT_DELETE,
        actor_id=user.id,
        ip=ip,
        resource_type="user",
        resource_id=user.id,
    )
    await repository.delete_user(session, user.id)
    await session.commit()


async def get_active_user(session: AsyncSession, user_id: uuid.UUID) -> User | None:
    """The user if they exist and are enabled. Disabling an account takes effect at once."""
    user = await repository.get_user_by_id(session, user_id)
    return user if user is not None and user.is_active else None


async def _issue_session(
    session: AsyncSession,
    user: User,
    *,
    family_id: uuid.UUID,
    replaces: uuid.UUID | None,
    user_agent: str | None,
    ip: str | None,
    now: datetime,
) -> SessionResult:
    """Create a refresh token in the given family and an access token. The caller commits."""
    settings = get_settings()
    refresh_token = generate_refresh_token()
    refresh_token_max_age = settings.refresh_token_days * 24 * 60 * 60
    new_token_id = await repository.create_refresh_token(
        session,
        user_id=user.id,
        family_id=family_id,
        token_hash=hash_refresh_token(refresh_token),
        expires_at=now + timedelta(seconds=refresh_token_max_age),
        user_agent=user_agent,
        ip=ip,
    )
    if replaces is not None:
        await repository.link_replacement(session, replaces, new_token_id)
    return SessionResult(
        user=user,
        access_token=create_access_token(user.id, user.role),
        access_token_expires_in=settings.access_token_minutes * 60,
        refresh_token=refresh_token,
        refresh_token_max_age=refresh_token_max_age,
    )


async def purge_expired_refresh_tokens(
    session_factory: async_sessionmaker[AsyncSession], *, before: datetime
) -> int:
    async with session_factory() as session:
        count = await repository.purge_expired_refresh_tokens(session, before=before)
        await session.commit()
    return count
