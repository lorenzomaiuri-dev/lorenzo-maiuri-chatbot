import json
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.api import endpoints
from src.core.models import ChatStreamRequest


class FakeHandler:
    """Workflow handler that streams nothing and then returns or raises."""

    def __init__(self, outcome):
        self.outcome = outcome

    async def stream_events(self):
        for event in ():
            yield event

    def __await__(self):
        async def finish():
            if isinstance(self.outcome, Exception):
                raise self.outcome
            return self.outcome

        return finish().__await__()


async def stream(monkeypatch, outcome) -> list[tuple[str, dict]]:
    service = MagicMock(get_or_create_session=AsyncMock(return_value="chat"))
    service.get_history = AsyncMock(return_value=[])
    service.save_message = AsyncMock()
    monkeypatch.setattr(endpoints, "_service", lambda _: service)
    workflow = MagicMock()
    workflow.run.return_value = FakeHandler(outcome)
    monkeypatch.setattr("src.core.agent_orchestrator.get_main_agent_workflow", lambda: workflow)

    response = await endpoints.stream_chat_v2(ChatStreamRequest(message="hi"), MagicMock())
    events = []
    async for chunk in response.body_iterator:
        name, data = chunk.strip().split("\n")
        events.append((name.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return events


@pytest.mark.asyncio
async def test_workflow_error_becomes_error_event(monkeypatch, caplog):
    events = await stream(monkeypatch, RuntimeError("model not found"))
    assert [e for e, _ in events] == ["meta", "error", "done"]
    assert "model not found" in caplog.text
    assert "model not found" not in json.dumps(events)


@pytest.mark.asyncio
async def test_answer_that_was_not_streamed_is_sent(monkeypatch):
    result = MagicMock()
    result.response.content = "Hello"
    events = await stream(monkeypatch, result)
    assert events[1:] == [("token", {"text": "Hello"}), ("done", {"chatId": "chat"})]
