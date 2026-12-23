import re
import unicodedata
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import PurePosixPath
from typing import Any

from fastapi import UploadFile
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.errors import FileTooLarge
from app.core.pagination import decode_cursor, split_page
from app.modules.audit.service import record_audit_event
from app.modules.documents import repository
from app.modules.documents.errors import DocumentNotFound, DocumentNotReady, DuplicateDocument
from app.modules.documents.models import Document
from app.modules.ingestion.errors import PdfUnreadable
from app.modules.ingestion.isolation import ParsingFailed, run_isolated
from app.modules.ingestion.parsing import inspect_and_hash
from app.modules.ingestion.validate import UploadLimits

DOCUMENT_UPLOAD = "document.upload"
DOCUMENT_DELETE = "document.delete"
SHA256_UNIQUE_INDEX = "documents_owner_sha256_uidx"
MAX_TITLE_LENGTH = 200
MAX_FILENAME_LENGTH = 255
FALLBACK_FILENAME = "document"

# Removes text derived from a document (analyses) in the delete transaction. Passed in by the
# router, because the analysis module already depends on this one.
Purge = Callable[[AsyncSession, uuid.UUID, uuid.UUID], Awaitable[None]]


@dataclass(frozen=True)
class StoredUpload:
    """The new document and the bytes it came from, which only the processing task needs. The
    bytes are not stored anywhere (ADR-006); they live in memory until that task ends."""

    document: Document
    data: bytes


def clean_filename(raw: str | None) -> str:
    """A safe display name. It is only ever shown, never used as a path.

    Directory parts (from either kind of separator) and control characters are removed, and
    the result is cut to the column limit.
    """
    name = (raw or "").replace("\\", "/")
    name = PurePosixPath(name).name
    name = "".join(char for char in name if unicodedata.category(char) != "Cc").strip()
    if name in {".", ".."}:
        return FALLBACK_FILENAME
    return name[:MAX_FILENAME_LENGTH] or FALLBACK_FILENAME


def default_title(filename: str) -> str:
    stem = PurePosixPath(filename).stem or filename
    return re.sub(r"\s+", " ", stem).strip()[:MAX_TITLE_LENGTH] or FALLBACK_FILENAME


def _violates_sha256_index(error: IntegrityError) -> bool:
    # Same approach as the email index in the auth service: read the index name from the
    # driver's exception instead of matching on message text.
    cause = error.orig.__cause__ if error.orig is not None else None
    return getattr(cause, "constraint_name", None) == SHA256_UNIQUE_INDEX


async def upload_document(
    session: AsyncSession,
    *,
    owner_id: uuid.UUID,
    upload: UploadFile,
    title: str | None,
    ip: str | None,
) -> StoredUpload:
    settings = get_settings()
    # Reads one byte more than the cap, so an oversized file is noticed without reading all of it.
    data = await upload.read(settings.upload_max_bytes + 1)
    if len(data) > settings.upload_max_bytes:
        raise FileTooLarge

    filename = clean_filename(upload.filename)
    limits = UploadLimits(
        max_pages=settings.upload_max_pages, max_text_chars=settings.upload_max_text_chars
    )
    try:
        inspected, sha256 = await run_isolated(
            inspect_and_hash,
            data,
            filename,
            limits,
            timeout_seconds=settings.parse_timeout_seconds,
            memory_limit_mb=settings.parse_memory_limit_mb,
        )
    except ParsingFailed as error:
        # A parser that hangs, crashes or runs out of memory reads as an unreadable file.
        raise PdfUnreadable from error

    try:
        document = await repository.create_document(
            session,
            owner_id=owner_id,
            title=title or default_title(filename),
            filename=filename,
            mime_type=inspected.mime_type,
            size_bytes=len(data),
            sha256=sha256,
            page_count=inspected.page_count,
        )
    except IntegrityError as error:
        # Insert first and let the unique index decide. A "look first" check could let two
        # simultaneous uploads of the same file both succeed.
        if not _violates_sha256_index(error):
            raise
        raise DuplicateDocument from error
    await record_audit_event(
        session,
        action=DOCUMENT_UPLOAD,
        actor_id=owner_id,
        resource_type="document",
        resource_id=document.id,
        ip=ip,
    )
    await session.commit()
    return StoredUpload(document=document, data=data)


async def get_document(
    session: AsyncSession, *, owner_id: uuid.UUID, document_id: uuid.UUID
) -> Document:
    document = await repository.get_document(session, owner_id=owner_id, document_id=document_id)
    if document is None:
        raise DocumentNotFound
    return document


async def delete_document(
    session: AsyncSession,
    *,
    owner_id: uuid.UUID,
    document_id: uuid.UUID,
    ip: str | None,
    purge: Purge,
) -> None:
    deleted = await repository.soft_delete_document(
        session, owner_id=owner_id, document_id=document_id
    )
    if not deleted:
        raise DocumentNotFound
    # The document row stays for the retention period, but its text must not: a user who
    # deletes a confidential document expects it gone, not kept for 30 days (ADR-036).
    await repository.delete_chunks(session, owner_id=owner_id, document_id=document_id)
    await purge(session, owner_id, document_id)
    await record_audit_event(
        session,
        action=DOCUMENT_DELETE,
        actor_id=owner_id,
        resource_type="document",
        resource_id=document_id,
        ip=ip,
    )
    await session.commit()


@dataclass(frozen=True)
class DocumentList:
    items: list[Any]
    next_cursor: str | None


async def list_documents(
    session: AsyncSession, *, owner_id: uuid.UUID, cursor: str | None, limit: int
) -> DocumentList:
    after = decode_cursor(cursor) if cursor else None
    rows = await repository.list_documents(session, owner_id=owner_id, after=after, limit=limit + 1)
    items, next_cursor = split_page(rows, limit, lambda row: (row.created_at, row.id))
    return DocumentList(items=items, next_cursor=next_cursor)


async def list_chunks(
    session: AsyncSession, *, owner_id: uuid.UUID, document_id: uuid.UUID
) -> list[Any]:
    """The text of a ready document. A missing, foreign or deleted one is DocumentNotFound."""
    document = await get_document(session, owner_id=owner_id, document_id=document_id)
    if document.status != "ready":
        raise DocumentNotReady
    return await repository.list_chunks(session, owner_id=owner_id, document_id=document_id)


async def purge_deleted_documents(
    session_factory: async_sessionmaker[AsyncSession], *, before: datetime
) -> int:
    async with session_factory() as session:
        count = await repository.purge_deleted_documents(session, before=before)
        await session.commit()
    return count
