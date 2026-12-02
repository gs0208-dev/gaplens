import os
import time

import pytest

from app.modules.ingestion.errors import EncryptedPdf
from app.modules.ingestion.isolation import ParsingFailed, ParsingTimedOut, run_isolated
from app.modules.ingestion.parsing import prepare_chunks
from tests.sop_fixtures import SOP_TEXT

LIMITS = {"timeout_seconds": 20.0, "memory_limit_mb": 512}


def add(left: int, right: int) -> int:
    return left + right


def refuse_encrypted() -> None:
    raise EncryptedPdf


def fail_with_text(text: str) -> None:
    raise ValueError(text)


def loop_forever() -> None:
    while True:
        pass


def allocate(megabytes: int) -> int:
    return len(bytearray(megabytes * 1024 * 1024))


def crash() -> None:
    os._exit(3)


async def test_the_result_comes_back() -> None:
    assert await run_isolated(add, 2, 3, **LIMITS) == 5


async def test_real_parsing_runs_in_the_child() -> None:
    chunks = await run_isolated(prepare_chunks, SOP_TEXT.encode(), "text/markdown", **LIMITS)
    assert [chunk.section_label for chunk in chunks][1:3] == ["1.1-1.2", "2.1-2.2"]


async def test_a_domain_error_comes_back_unchanged() -> None:
    with pytest.raises(EncryptedPdf):
        await run_isolated(refuse_encrypted, **LIMITS)


async def test_any_other_error_is_parsing_failed_without_its_message() -> None:
    with pytest.raises(ParsingFailed) as raised:
        await run_isolated(fail_with_text, "secret clause", **LIMITS)
    assert "secret clause" not in repr(raised.value)
    assert raised.value.__cause__ is None


async def test_a_child_that_never_finishes_is_killed_at_the_deadline() -> None:
    started = time.perf_counter()
    with pytest.raises(ParsingTimedOut):
        await run_isolated(loop_forever, timeout_seconds=1.0, memory_limit_mb=512)
    assert time.perf_counter() - started < 10


async def test_an_allocation_over_the_memory_cap_fails() -> None:
    with pytest.raises(ParsingFailed):
        await run_isolated(allocate, 2048, timeout_seconds=20.0, memory_limit_mb=512)


async def test_a_child_that_dies_is_parsing_failed() -> None:
    with pytest.raises(ParsingFailed):
        await run_isolated(crash, **LIMITS)
