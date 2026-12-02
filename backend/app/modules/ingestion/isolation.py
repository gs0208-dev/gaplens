"""Run a parsing function in a short-lived child process that can be killed (ADR-051).

A parser bug can make pypdf loop or allocate without end on a crafted file. A thread cannot be
stopped, a process can: the child gets a memory cap and a deadline, and is killed when the
deadline passes.
"""

import multiprocessing
import resource
from collections.abc import Callable
from multiprocessing.connection import Connection
from typing import Any

from starlette.concurrency import run_in_threadpool

from app.core.errors import DomainError

MEGABYTE = 1024 * 1024


class ParsingFailed(Exception):
    """The child crashed, ran out of memory or raised something unexpected."""


class ParsingTimedOut(ParsingFailed):
    """The child did not finish in time and was killed."""


def _child(
    connection: Connection, function: Callable[..., Any], args: tuple[Any, ...], memory: int
) -> None:
    # Address space, not resident memory: a runaway allocation fails with MemoryError.
    resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
    try:
        outcome: tuple[str, Any] = ("ok", function(*args))
    except DomainError as error:
        outcome = ("domain_error", error)
    except Exception:
        # The exception itself stays here: its message may quote the file.
        outcome = ("failed", None)
    connection.send(outcome)
    connection.close()


def _run(function: Callable[..., Any], args: tuple[Any, ...], timeout: float, memory: int) -> Any:
    # spawn starts a clean interpreter instead of copying this process with its threads,
    # sockets and loaded model, which fork would do.
    context = multiprocessing.get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(target=_child, args=(sender, function, args, memory), daemon=True)
    process.start()
    sender.close()
    try:
        # True when a result arrived or when the child died without sending one (EOF).
        if not receiver.poll(timeout):
            raise ParsingTimedOut
        status, value = receiver.recv()
    except EOFError as error:
        raise ParsingFailed from error
    finally:
        if process.is_alive():
            process.kill()
        process.join()
        receiver.close()
    if status == "ok":
        return value
    if status == "domain_error":
        raise value
    raise ParsingFailed


async def run_isolated[T](
    function: Callable[..., T],
    *args: Any,
    timeout_seconds: float,
    memory_limit_mb: int,
) -> T:
    """`function(*args)` in a child process. Domain errors come back unchanged; a timeout, a
    crash or any other error is ParsingFailed. `function` must be importable by name."""
    result: T = await run_in_threadpool(
        _run, function, args, timeout_seconds, memory_limit_mb * MEGABYTE
    )
    return result
