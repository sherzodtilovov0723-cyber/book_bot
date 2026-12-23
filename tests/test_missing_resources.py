import asyncio
from types import SimpleNamespace

import pytest
from aiogram.exceptions import TelegramForbiddenError
from aiogram.methods import SendMessage
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import services.missing_resources as missing_resources
from database.models import MissingResourceRequest, MissingResourceStatus
from handlers.search import _admin_keyboard, _admin_notification, _notify_admins
from middlewares.missing_request_throttle import MissingRequestThrottle


def test_missing_request_claim_is_exclusive_and_releasable(monkeypatch):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as connection:
            await connection.run_sync(MissingResourceRequest.__table__.create)
        session_factory = async_sessionmaker(
            engine,
            class_=AsyncSession,
            expire_on_commit=False,
        )
        monkeypatch.setattr(missing_resources, "async_session", session_factory)

        async with session_factory() as session:
            request = MissingResourceRequest(
                user_id=123456,
                user_username="reader",
                query_text="missing book",
            )
            session.add(request)
            await session.commit()
            request_id = request.id

        assert await missing_resources.claim_request(request_id, 1001) is not None
        assert await missing_resources.claim_request(request_id, 1002) is None

        await missing_resources.release_claim(request_id, 1001)
        claimed = await missing_resources.claim_request(request_id, 1002)
        assert claimed is not None
        assert claimed.claimed_by == 1002
        assert await missing_resources.ignore_request(request_id)
        assert not await missing_resources.ignore_request(request_id)
        assert await missing_resources.claim_request(request_id, 1003) is None

        async with session_factory() as session:
            stored = await session.scalar(
                select(MissingResourceRequest).where(
                    MissingResourceRequest.id == request_id
                )
            )
            assert stored is not None
            assert stored.status == MissingResourceStatus.IGNORED
            assert stored.claimed_by is None

        await engine.dispose()

    asyncio.run(run())


def test_missing_request_throttle_limits_per_user_and_expires(monkeypatch):
    async def run():
        now = 10_000.0
        monkeypatch.setattr(
            "middlewares.missing_request_throttle.time.monotonic",
            lambda: now,
        )
        throttle = MissingRequestThrottle(limit=2, window_seconds=60)

        assert await throttle.allow(1)
        assert await throttle.allow(1)
        assert not await throttle.allow(1)
        assert await throttle.allow(2)

        now += 61
        assert await throttle.allow(1)

    asyncio.run(run())


def test_admin_notification_escapes_untrusted_text_and_uses_required_callbacks():
    request = MissingResourceRequest(
        id=7,
        user_id=123456,
        user_username="reader<&",
        query_text="<script>alert('x')</script>",
    )

    notification = _admin_notification(request)
    keyboard = _admin_keyboard(request.id)
    callback_data = [
        button.callback_data
        for row in keyboard.inline_keyboard
        for button in row
    ]

    assert "&lt;script&gt;" in notification
    assert "@reader&lt;&amp;" in notification
    assert "add_req:7" in callback_data
    assert "ignore_req:7" in callback_data


@pytest.mark.parametrize(
    ("group_id", "outcomes", "expected_recipients", "delivered"),
    [
        (
            -100123,
            {-100123: "forbidden", 1001: None, 1002: None},
            [-100123, 1001, 1002],
            True,
        ),
        (-100123, {-100123: None}, [-100123], True),
        (None, {1001: "forbidden", 1002: "forbidden"}, [1001, 1002], False),
    ],
)
def test_admin_notification_falls_back_and_reports_delivery(
    monkeypatch,
    group_id,
    outcomes,
    expected_recipients,
    delivered,
):
    class FakeBot:
        def __init__(self):
            self.recipients = []

        async def send_message(self, *, chat_id, text, reply_markup):
            self.recipients.append(chat_id)
            assert "missing book" in text
            assert reply_markup is not None
            outcome = outcomes[chat_id]
            if outcome == "forbidden":
                raise TelegramForbiddenError(
                    method=SendMessage(chat_id=chat_id, text=text),
                    message="bot cannot message this chat",
                )

    async def run():
        monkeypatch.setattr("handlers.search.config.ADMIN_GROUP_ID", group_id)
        monkeypatch.setattr("handlers.search.config.ADMIN_IDS", [1001, 1002])
        request = MissingResourceRequest(
            id=8,
            user_id=123456,
            query_text="missing book",
        )
        bot = FakeBot()
        result = await _notify_admins(SimpleNamespace(bot=bot), request)
        assert result is delivered
        assert bot.recipients == expected_recipients

    asyncio.run(run())
