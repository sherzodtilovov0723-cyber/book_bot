import asyncio

import pytest

import services.ai_chat as ai_chat
from config import config
from handlers.ai_chat import _split_escaped
from services.ai_chat import AIChatService, AIServiceError


def test_ai_service_requires_api_key(monkeypatch):
    monkeypatch.setattr(config, "OPENAI_API_KEY", "")
    service = AIChatService()

    async def run():
        with pytest.raises(AIServiceError) as error:
            await service.answer(
                user_id=123,
                question="What is mechanics?",
                language="en",
                history=[],
            )
        assert error.value.message_key == "ai_not_configured"

    asyncio.run(run())


def test_ai_service_sends_library_context_and_recent_conversation(monkeypatch):
    calls = []

    class FakeResponse:
        status = 200

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def json(self):
            return {"choices": [{"message": {"content": "Mechanics studies motion."}}]}

    class FakeSession:
        def __init__(self, *, timeout):
            assert timeout.total == 45

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        def post(self, url, *, headers, json):
            calls.append((url, headers, json))
            return FakeResponse()

    async def relevant_records(_query, *, limit):
        assert limit == 3
        return [{"title": "Mechanics introduction"}]

    monkeypatch.setattr(config, "OPENAI_API_KEY", "test-api-key")
    monkeypatch.setattr(config, "OPENAI_MODEL", "test-model")
    monkeypatch.setattr(ai_chat.aiohttp, "ClientSession", FakeSession)
    monkeypatch.setattr(ai_chat.library_grouping, "relevant_records", relevant_records)
    service = AIChatService()

    answer = asyncio.run(
        service.answer(
            user_id=123,
            question="Explain mechanics",
            language="en",
            history=[{"role": "user", "content": "Hello"}],
        )
    )

    assert answer == "Mechanics studies motion."
    url, headers, payload = calls[0]
    assert url == ai_chat.OPENAI_CHAT_URL
    assert headers["Authorization"] == "Bearer test-api-key"
    assert payload["model"] == "test-model"
    assert payload["messages"][1] == {"role": "user", "content": "Hello"}
    assert "Mechanics introduction" in payload["messages"][0]["content"]


def test_ai_service_enforces_per_user_rate_limit():
    service = AIChatService()

    async def run():
        for _ in range(ai_chat.MAX_REQUESTS_PER_MINUTE):
            await service._check_rate_limit(123)
        with pytest.raises(AIServiceError) as error:
            await service._check_rate_limit(123)
        assert error.value.message_key == "ai_rate_limited"

    asyncio.run(run())


@pytest.mark.parametrize(
    ("provider_error", "expected_key"),
    [
        (
            {"type": "insufficient_quota", "code": "credit_balance_exhausted"},
            "ai_quota_exhausted",
        ),
        ({"type": "rate_limit_exceeded", "code": "rate_limit_exceeded"}, "ai_provider_busy"),
    ],
)
def test_ai_service_distinguishes_quota_from_rate_limit(
    monkeypatch,
    provider_error,
    expected_key,
):
    class FakeResponse:
        status = 429

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def json(self):
            return {"error": provider_error}

    class FakeSession:
        def __init__(self, *, timeout):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        def post(self, *_args, **_kwargs):
            return FakeResponse()

    async def relevant_records(_query, *, limit):
        return []

    monkeypatch.setattr(config, "OPENAI_API_KEY", "test-api-key")
    monkeypatch.setattr(ai_chat.aiohttp, "ClientSession", FakeSession)
    monkeypatch.setattr(ai_chat.library_grouping, "relevant_records", relevant_records)

    async def run():
        with pytest.raises(AIServiceError) as error:
            await AIChatService().answer(
                user_id=123,
                question="Test question",
                language="en",
                history=[],
            )
        assert error.value.message_key == expected_key

    asyncio.run(run())


def test_ai_reply_html_is_escaped_and_split_without_cutting_entities():
    text = "<unsafe & answer>"

    chunks = _split_escaped(text)

    assert chunks == ["&lt;unsafe &amp; answer&gt;"]


def test_ai_reply_chunking_does_not_exceed_telegram_limit():
    chunks = _split_escaped("<" * 900)

    assert len(chunks) > 1
    assert all(len(chunk) <= 3500 for chunk in chunks)
    assert "".join(chunks) == "&lt;" * 900
