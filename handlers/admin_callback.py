from __future__ import annotations

from html import escape

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup
from sqlalchemy import select

from config import config
from database.engine import async_session
from database.models import (
    Category,
    CategoryType,
)
from services.missing_resources import claim_request, ignore_request, release_claim
from states.states import AdminStates

router = Router(name="missing_resource_admin")


def _subject_selection_keyboard(subjects: list[Category]) -> InlineKeyboardMarkup:
    buttons = [
        [
            InlineKeyboardButton(
                text=subject.slug[:64],
                callback_data=f"admin:book_cat:{subject.id}",
            )
        ]
        for subject in subjects
    ]
    buttons.append([
        InlineKeyboardButton(
            text="⬅️ Admin menyusi",
            callback_data="admin:back_to_menu",
        )
    ])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def _is_admin(user_id: int) -> bool:
    return user_id in config.ADMIN_IDS


@router.callback_query(F.data.startswith("add_req:"))
async def start_add_missing_request(
    callback: CallbackQuery,
    state: FSMContext,
) -> None:
    if not _is_admin(callback.from_user.id):
        await callback.answer("Admin emas", show_alert=True)
        return
    if callback.message is None:
        await callback.answer("So'rov xabariga kira olmadim.", show_alert=True)
        return

    try:
        request_id = int((callback.data or "").split(":", maxsplit=1)[1])
    except (IndexError, ValueError):
        await callback.answer("So'rov ID noto'g'ri.", show_alert=True)
        return

    previous_data = await state.get_data()
    previous_request_id = previous_data.get("missing_request_id")
    if isinstance(previous_request_id, int):
        await release_claim(previous_request_id, callback.from_user.id)
    await state.clear()

    request = await claim_request(request_id, callback.from_user.id)
    if request is None:
        await callback.answer(
            "So'rov allaqachon ko'rib chiqilgan yoki boshqa admin ishlayapti.",
            show_alert=True,
        )
        return

    async with async_session() as session:
        result = await session.execute(
            select(Category)
            .where(Category.category_type == CategoryType.SUBJECT)
            .order_by(Category.slug)
        )
        subjects = result.scalars().all()

    if not subjects:
        await release_claim(request_id, callback.from_user.id)
        await callback.answer("Avval bazaga fan qo'shing.", show_alert=True)
        return

    await state.update_data(
        missing_request_id=request.id,
        title=request.query_text,
        notification_chat_id=callback.message.chat.id,
        notification_message_id=callback.message.message_id,
    )
    await state.set_state(AdminStates.add_book_category)
    try:
        await callback.message.answer(
            f"<b>📚 So'rovni bazaga qo'shish</b>\n\n"
            f"<b>So'rov:</b> {escape(request.query_text)}\n\n"
            "Resurs qaysi fanga tegishli?",
            reply_markup=_subject_selection_keyboard(subjects),
        )
    except TelegramAPIError:
        await release_claim(request.id, callback.from_user.id)
        await state.clear()
        raise
    await callback.answer("Kitob qo'shish bosqichi boshlandi.")


@router.callback_query(F.data.startswith("ignore_req:"))
async def ignore_missing_request(callback: CallbackQuery) -> None:
    if not _is_admin(callback.from_user.id):
        await callback.answer("Admin emas", show_alert=True)
        return

    try:
        request_id = int((callback.data or "").split(":", maxsplit=1)[1])
    except (IndexError, ValueError):
        await callback.answer("So'rov ID noto'g'ri.", show_alert=True)
        return

    if not await ignore_request(request_id):
        await callback.answer("So'rov allaqachon ko'rib chiqilgan.", show_alert=True)
        return

    if callback.message:
        original_text = callback.message.html_text or callback.message.text or ""
        await callback.message.edit_text(
            f"{original_text}\n\n"
            f"<b>❌ Rad etildi:</b> {escape(callback.from_user.full_name)}",
            reply_markup=None,
        )
    await callback.answer("So'rov rad etildi.")
