from __future__ import annotations

from html import escape

from aiogram import F, Router
from aiogram.enums import ChatAction
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from keyboards.inline import main_menu_keyboard
from services.ai_chat import AIServiceError, ai_chat_service
from states.states import NavigationStates

router = Router(name="ai_chat")
MAX_QUESTION_LENGTH = 4000
TELEGRAM_HTML_CHUNK_LENGTH = 3500


def _split_escaped(text: str) -> list[str]:
    chunks: list[str] = []
    current = ""
    for character in text:
        escaped_character = escape(character)
        if len(current) + len(escaped_character) > TELEGRAM_HTML_CHUNK_LENGTH:
            chunks.append(current)
            current = ""
        current += escaped_character
    if current:
        chunks.append(current)
    return chunks


@router.message(NavigationStates.ai_chat, Command("cancel"))
async def cancel_ai_chat(message: Message, state: FSMContext, _):
    await state.clear()
    await message.answer(_("main_menu"), reply_markup=main_menu_keyboard(_))


@router.message(NavigationStates.ai_chat, F.text & ~F.text.startswith("/"))
async def answer_ai_question(
    message: Message,
    state: FSMContext,
    lang: str,
    _,
) -> None:
    question = (message.text or "").strip()
    if not question:
        await message.answer(_("ai_empty_question"))
        return
    if len(question) > MAX_QUESTION_LENGTH:
        await message.answer(_("ai_question_too_long"))
        return
    user = message.from_user
    if user is None:
        await message.answer(_("ai_request_failed"))
        return

    state_data = await state.get_data()
    history = state_data.get("ai_history", [])
    if not isinstance(history, list):
        history = []
    history = [
        item
        for item in history
        if isinstance(item, dict)
        and item.get("role") in {"user", "assistant"}
        and isinstance(item.get("content"), str)
    ][-8:]

    await message.bot.send_chat_action(message.chat.id, ChatAction.TYPING)
    try:
        answer = await ai_chat_service.answer(
            user_id=user.id,
            question=question,
            language=lang,
            history=history,
        )
    except AIServiceError as error:
        await message.answer(_(error.message_key))
        return

    updated_history = [
        *history,
        {"role": "user", "content": question},
        {"role": "assistant", "content": answer},
    ][-8:]
    await state.update_data(ai_history=updated_history)
    chunks = _split_escaped(answer)
    for index, chunk in enumerate(chunks):
        await message.answer(
            chunk,
            reply_markup=(
                main_menu_keyboard(_)
                if index == len(chunks) - 1
                else None
            ),
        )


@router.message(NavigationStates.ai_chat)
async def reject_non_text_ai_message(message: Message, _):
    await message.answer(_("ai_text_only"))
