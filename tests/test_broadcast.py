import asyncio

import pytest
from aiogram.exceptions import TelegramForbiddenError, TelegramNetworkError
from aiogram.methods import SendMessage

from services.broadcast import send_broadcast


class FakeBot:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls: list[tuple[int, str]] = []

    async def send_message(self, chat_id: int, text: str):
        self.calls.append((chat_id, text))
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome


def test_broadcast_retries_network_failure(monkeypatch):
    async def no_wait(_seconds):
        return None

    monkeypatch.setattr("services.broadcast.asyncio.sleep", no_wait)
    method = SendMessage(chat_id=101, text="Hello")
    bot = FakeBot([
        TelegramNetworkError(method=method, message="temporary"),
        None,
    ])

    sent, failures = asyncio.run(send_broadcast(bot, [101], "Hello"))

    assert sent == 1
    assert failures == {}
    assert bot.calls == [(101, "Hello"), (101, "Hello")]


def test_broadcast_reports_users_the_bot_cannot_contact(monkeypatch):
    async def no_wait(_seconds):
        return None

    monkeypatch.setattr("services.broadcast.asyncio.sleep", no_wait)
    method = SendMessage(chat_id=202, text="Hello")
    bot = FakeBot([
        None,
        TelegramForbiddenError(method=method, message="bot was blocked"),
    ])

    sent, failures = asyncio.run(send_broadcast(bot, [101, 202], "Hello"))

    assert sent == 1
    assert failures == {"blocked_or_not_started": 1}
