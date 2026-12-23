from __future__ import annotations

import asyncio
import logging
from html import escape

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError, TelegramRetryAfter
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)
from config import config
from database import requests as db
from database.engine import async_session
from database.models import MissingResourceRequest
from keyboards.inline import categories_keyboard, search_results_keyboard
from middlewares.missing_request_throttle import MissingRequestThrottle
from states.states import NavigationStates

router = Router(name="search")
logger = logging.getLogger(__name__)
missing_request_throttle = MissingRequestThrottle(limit=3, window_seconds=600)
MAX_QUERY_LENGTH = 500


def _admin_keyboard(request_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="➕ Bazaga qo'shish",
                callback_data=f"add_req:{request_id}",
            ),
            InlineKeyboardButton(
                text="❌ Rad etish",
                callback_data=f"ignore_req:{request_id}",
            ),
        ]
    ])


def _admin_notification(request: MissingResourceRequest) -> str:
    username = f"@{escape(request.user_username)}" if request.user_username else "yo'q"
    return (
        "<b>🔎 Yangi topilmagan resurs so'rovi</b>\n\n"
        f"<b>So'rov ID:</b> <code>{request.id}</code>\n"
        f"<b>Foydalanuvchi ID:</b> <code>{request.user_id}</code>\n"
        f"<b>Username:</b> {username}\n"
        f"<b>Qidiruv:</b>\n{escape(request.query_text)}"
    )


async def _notify_admins(message: Message, request: MissingResourceRequest) -> bool:
    async def send_to(chat_id: int) -> bool:
        for attempt in range(3):
            try:
                await message.bot.send_message(
                    chat_id=chat_id,
                    text=_admin_notification(request),
                    reply_markup=_admin_keyboard(request.id),
                )
                return True
            except TelegramRetryAfter as error:
                if attempt == 2:
                    logger.warning(
                        "Telegram rate limit blocked missing-request notification "
                        "for request %s to recipient %s",
                        request.id,
                        chat_id,
                    )
                    return False
                await asyncio.sleep(error.retry_after)
            except TelegramAPIError as error:
                logger.warning(
                    "Telegram rejected missing-request notification for request %s "
                    "to recipient %s: %s",
                    request.id,
                    chat_id,
                    error,
                )
                return False
        return False

    if config.ADMIN_GROUP_ID is not None and await send_to(config.ADMIN_GROUP_ID):
        return True

    if not config.ADMIN_IDS:
        logger.error(
            "Missing-resource request %s could not be delivered: configure "
            "ADMIN_GROUP_ID or ADMIN_IDS",
            request.id,
        )
        return False

    delivered = False
    for chat_id in dict.fromkeys(config.ADMIN_IDS):
        delivered = await send_to(chat_id) or delivered
    if not delivered:
        logger.error(
            "Missing-resource request %s was saved but no admin could be notified. "
            "Private-chat admins must send /start to the bot, or configure a group "
            "chat ID in ADMIN_GROUP_ID and add the bot to that group.",
            request.id,
        )
    return delivered


async def _save_missing_request(message: Message, query: str) -> MissingResourceRequest:
    user = message.from_user
    if user is None:
        raise RuntimeError("Missing-resource search must come from a Telegram user")

    async with async_session() as session:
        request = MissingResourceRequest(
            user_id=user.id,
            user_username=user.username,
            query_text=query,
        )
        session.add(request)
        await session.commit()
        await session.refresh(request)
        return request


@router.message(NavigationStates.searching_catalog, F.text)
async def search_catalog(
    message: Message,
    state: FSMContext,
    lang: str,
    _,
) -> None:
    query = (message.text or "").strip()
    if not query:
        await message.answer(_("search_prompt"))
        return
    if len(query) > MAX_QUERY_LENGTH:
        await message.answer(_("search_query_too_long"))
        return

    categories, books = await db.search_catalog(query, lang)
    if categories or books:
        await message.answer(
            _("search_results", query=escape(query)),
            reply_markup=search_results_keyboard(
                categories,
                books,
                _,
                language_code=lang,
            ),
        )
        await state.set_state(NavigationStates.main_menu)
        return

    await message.answer(
        _("search_no_results", query=escape(query)),
        reply_markup=categories_keyboard([], {}, _),
    )

    user = message.from_user
    if user is None:
        logger.error("Cannot record missing-resource search without a user")
        await state.set_state(NavigationStates.main_menu)
        return

    if not await missing_request_throttle.allow(user.id):
        await message.answer(_("search_request_rate_limited"))
        await state.set_state(NavigationStates.main_menu)
        return

    request = await _save_missing_request(message, query)
    logger.info("Saved missing-resource request %s from user %s", request.id, user.id)
    if await _notify_admins(message, request):
        logger.info("Delivered missing-resource request %s to admin recipient(s)", request.id)
        await message.answer(_("search_request_forwarded"))
    else:
        await message.answer(_("search_request_saved_but_admin_unavailable"))
    await state.set_state(NavigationStates.main_menu)
