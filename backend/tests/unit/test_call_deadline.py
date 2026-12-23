import uuid

import pytest

from app.ai.calls import call_structured
from app.ai.errors import LLMTimeout
from app.ai.models import LlmCall
from app.ai.schemas import ChatAnswerOut, Turn
from tests.fakes.llm import FakeLLM


class MemoryRecorder:
    def __init__(self) -> None:
        self.rows: list[LlmCall] = []
        self.commits = 0

    def add(self, instance: object) -> None:
        assert isinstance(instance, LlmCall)
        self.rows.append(instance)

    async def commit(self) -> None:
        self.commits += 1


async def ask(llm: FakeLLM, recorder: MemoryRecorder, deadline: float | None) -> ChatAnswerOut:
    result = await call_structured(
        recorder,
        llm,
        owner_id=uuid.uuid4(),
        purpose="chat",
        prompt_version="chat.v1",
        system="system",
        messages=[Turn("user", "question")],
        output_model=ChatAnswerOut,
        max_tokens=100,
        deadline_seconds=deadline,
    )
    return result.parsed


async def test_a_call_past_the_deadline_is_a_recorded_timeout() -> None:
    llm, recorder = FakeLLM(), MemoryRecorder()
    llm.stall(5)

    with pytest.raises(LLMTimeout):
        await ask(llm, recorder, deadline=0.05)

    assert [(row.status, row.error_code) for row in recorder.rows] == [("timeout", "llm_timeout")]
    assert recorder.commits == 1


async def test_the_deadline_covers_the_repair_attempt_too() -> None:
    llm, recorder = FakeLLM(), MemoryRecorder()
    llm.reply_text("not json")
    llm.stall(0.0)
    llm.stall(5)

    with pytest.raises(LLMTimeout):
        await ask(llm, recorder, deadline=0.2)

    assert [row.status for row in recorder.rows] == ["invalid_output", "timeout"]


async def test_without_a_deadline_a_slow_reply_still_comes_back() -> None:
    llm, recorder = FakeLLM(), MemoryRecorder()
    llm.stall(0.05)
    llm.reply("An answer.", [1])

    answer = await ask(llm, recorder, deadline=None)

    assert answer.answer == "An answer."
    assert [row.status for row in recorder.rows] == ["ok"]
