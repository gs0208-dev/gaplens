"""The steps that read untrusted bytes, run in a child process by isolation.py.

The child imports this module before it runs anything, so it imports only parsing code: no
database, no embedding model, no settings.
"""

import hashlib

from app.modules.ingestion.chunker import Chunk, chunk_document
from app.modules.ingestion.structure import extract_document
from app.modules.ingestion.validate import InspectedUpload, UploadLimits, inspect_upload


def inspect_and_hash(
    data: bytes, filename: str, limits: UploadLimits
) -> tuple[InspectedUpload, str]:
    """Upload checks plus the hash, in one child process."""
    return inspect_upload(data, filename, limits), hashlib.sha256(data).hexdigest()


def prepare_chunks(data: bytes, mime_type: str) -> list[Chunk]:
    return chunk_document(extract_document(data, mime_type))
