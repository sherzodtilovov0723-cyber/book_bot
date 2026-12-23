from __future__ import annotations

import logging
from dataclasses import replace
from html import escape

from aiogram import F, Bot, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from config import config
from database.engine import async_session
from database.models import (
    CategorizedContent,
    Channel,
    Direction,
    Program,
    RawContent,
    Subject,
)
from keyboards.callback_data import CatalogCallback, MaterialCallback
from services.channel_catalog import extract_bot_message, store_indexed_message
from services.document_text import extract_bot_document_text, is_supported_document
from services.grouping_service import library_grouping
from services.mechanics_catalog import sync_raw_content_catalog
from states.states import CatalogingStates

router = Router(name="channel_catalog")
logger = logging.getLogger(__name__)


def _is_admin(user_id: int) -> bool:
    return user_id in config.ADMIN_IDS


def _catalog_keyboard(
    items: list[tuple[int, str]],
    action: str,
    *,
    add_action: str | None = None,
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for item_id, title in items[:50]:
        builder.button(
            text=title[:60],
            callback_data=CatalogCallback(action=action, item_id=item_id).pack(),
        )
    if add_action:
        builder.button(
            text="➕ Yangi qo'shish",
            callback_data=CatalogCallback(action=add_action).pack(),
        )
    builder.adjust(1)
    return builder.as_markup()


async def _content_summary(raw_content_id: int) -> str | None:
    async with async_session() as session:
        result = await session.execute(
            select(RawContent, Channel)
            .join(Channel, Channel.id == RawContent.channel_id)
            .where(RawContent.id == raw_content_id)
        )
        row = result.one_or_none()
        if row is None:
            return None
        raw, channel = row

    snippet = raw.text.strip()
    if len(snippet) > 1800:
        snippet = snippet[:1800] + "…"
    lines = [
        f"<b>Manba:</b> {escape(channel.title or str(channel.telegram_chat_id))}",
        f"<b>Xabar ID:</b> <code>{raw.message_id}</code>",
        f"<b>Media:</b> {escape(raw.media_type or 'matn / havola')}",
    ]
    if snippet:
        lines.extend(["", escape(snippet)])
    if raw.links:
        lines.extend(["", "<b>Havolalar:</b>"])
        lines.extend(escape(link) for link in raw.links[:10])
    return "\n".join(lines)


async def _show_directions(message: Message, state: FSMContext, *, edit: bool) -> None:
    data = await state.get_data()
    content_id = data.get("raw_content_id")
    summary = await _content_summary(content_id) if content_id else None
    if summary is None:
        await state.clear()
        text = "Saralanmagan kontent topilmadi. Yangi xabarlar kelgach yana /catalog yuboring."
        if edit:
            await message.edit_text(text)
        else:
            await message.answer(text)
        return

    async with async_session() as session:
        result = await session.execute(select(Direction).order_by(Direction.title))
        choices = [(item.id, item.title) for item in result.scalars()]
    await state.set_state(CatalogingStates.choosing_direction)
    text = f"<b>1/3 — Yo'nalishni tanlang</b>\n\n{summary}"
    markup = _catalog_keyboard(choices, "direction", add_action="new_direction")
    if edit:
        await message.edit_text(text, reply_markup=markup)
    else:
        await message.answer(text, reply_markup=markup)


async def _show_subjects(
    message: Message,
    state: FSMContext,
    direction_id: int,
    *,
    edit: bool,
) -> None:
    data = await state.get_data()
    summary = await _content_summary(data["raw_content_id"])
    async with async_session() as session:
        direction = await session.get(Direction, direction_id)
        result = await session.execute(
            select(Subject)
            .where(Subject.direction_id == direction_id)
            .order_by(Subject.title)
        )
        choices = [(item.id, item.title) for item in result.scalars()]
    if direction is None or summary is None:
        await state.clear()
        await message.answer("Kontent yoki yo'nalish topilmadi. /catalog buyrug'ini qayta yuboring.")
        return

    await state.update_data(direction_id=direction_id)
    await state.set_state(CatalogingStates.choosing_subject)
    text = (
        f"<b>2/3 — Mexanika bo'limini tanlang ({escape(direction.title)})</b>\n\n"
        f"{summary}"
    )
    markup = _catalog_keyboard(choices, "subject", add_action="new_subject")
    if edit:
        await message.edit_text(text, reply_markup=markup)
    else:
        await message.answer(text, reply_markup=markup)


async def _show_programs(
    message: Message,
    state: FSMContext,
    subject_id: int,
    *,
    edit: bool,
) -> None:
    data = await state.get_data()
    summary = await _content_summary(data["raw_content_id"])
    async with async_session() as session:
        subject = await session.get(Subject, subject_id)
        result = await session.execute(
            select(Program)
            .where(Program.subject_id == subject_id)
            .order_by(Program.title)
        )
        choices = [(item.id, item.title) for item in result.scalars()]
    if subject is None or summary is None:
        await state.clear()
        await message.answer("Kontent yoki bo'lim topilmadi. /catalog buyrug'ini qayta yuboring.")
        return

    await state.update_data(subject_id=subject_id)
    await state.set_state(CatalogingStates.choosing_program)
    text = (
        f"<b>3/3 — Dastur yoki mavzuni tanlang ({escape(subject.title)})</b>\n\n"
        f"{summary}"
    )
    markup = _catalog_keyboard(choices, "program", add_action="new_program")
    if edit:
        await message.edit_text(text, reply_markup=markup)
    else:
        await message.answer(text, reply_markup=markup)


async def _show_next(message: Message, state: FSMContext, *, edit: bool) -> None:
    await state.clear()
    async with async_session() as session:
        result = await session.execute(
            select(RawContent.id)
            .where(RawContent.status == "uncategorized")
            .order_by(RawContent.message_id, RawContent.id)
            .limit(1)
        )
        raw_content_id = result.scalar_one_or_none()
    if raw_content_id is None:
        text = "✅ Hozircha saralanmagan kontent yo'q."
        if edit:
            await message.edit_text(text)
        else:
            await message.answer(text)
        return
    await state.update_data(raw_content_id=raw_content_id)
    await _show_directions(message, state, edit=edit)


@router.message(Command("catalog"))
async def start_cataloging(message: Message, state: FSMContext) -> None:
    if not message.from_user or not _is_admin(message.from_user.id):
        await message.answer("⛔ Bu buyruq faqat adminlar uchun.")
        return
    await _show_next(message, state, edit=False)


@router.callback_query(CatalogCallback.filter())
async def catalog_step(
    callback: CallbackQuery,
    callback_data: CatalogCallback,
    state: FSMContext,
) -> None:
    if not _is_admin(callback.from_user.id):
        await callback.answer("Admin ruxsati kerak.", show_alert=True)
        return

    data = await state.get_data()
    if not data.get("raw_content_id"):
        await callback.answer("Avval /catalog buyrug'ini yuboring.", show_alert=True)
        return

    if callback_data.action == "direction":
        async with async_session() as session:
            direction = await session.get(Direction, callback_data.item_id)
        if direction is None:
            await callback.answer("Yo'nalish topilmadi.", show_alert=True)
            return
        await _show_subjects(callback.message, state, direction.id, edit=True)
    elif callback_data.action == "subject":
        async with async_session() as session:
            subject = await session.get(Subject, callback_data.item_id)
        if subject is None or subject.direction_id != data.get("direction_id"):
            await callback.answer("Bo'lim joriy mexanikaga tegishli emas.", show_alert=True)
            return
        saved = await _categorize(
            data["raw_content_id"],
            data["direction_id"],
            subject.id,
            None,
        )
        if not saved:
            await callback.answer(
                "Kontent oldin saralangan yoki tanlovlar eskirgan.",
                show_alert=True,
            )
            return
        await callback.answer("Kontent bo'limga biriktirildi.")
        await _show_next(callback.message, state, edit=True)
        return
    elif callback_data.action == "program":
        async with async_session() as session:
            program = await session.get(Program, callback_data.item_id)
        if program is None or program.subject_id != data.get("subject_id"):
            await callback.answer("Dastur joriy bo'limga tegishli emas.", show_alert=True)
            return
        saved = await _categorize(
            data["raw_content_id"],
            data["direction_id"],
            data["subject_id"],
            program.id,
        )
        if not saved:
            await callback.answer("Kontent oldin saralangan yoki tanlovlar eskirgan.", show_alert=True)
            return
        await callback.answer("Kontent saralandi.")
        await _show_next(callback.message, state, edit=True)
        return
    elif callback_data.action == "new_direction":
        await state.set_state(CatalogingStates.adding_direction)
        await callback.message.edit_text("Yangi yo'nalish nomini yuboring:")
    elif callback_data.action == "new_subject":
        await state.set_state(CatalogingStates.adding_subject)
        await callback.message.edit_text("Joriy mexanika uchun yangi bo'lim nomini yuboring:")
    elif callback_data.action == "new_program":
        await state.set_state(CatalogingStates.adding_program)
        await callback.message.edit_text("Joriy bo'lim uchun yangi dastur yoki mavzu nomini yuboring:")
    else:
        await callback.answer("Noma'lum amal.", show_alert=True)
        return
    await callback.answer()


@router.message(CatalogingStates.adding_direction, F.text)
async def add_direction(message: Message, state: FSMContext) -> None:
    if not message.from_user or not _is_admin(message.from_user.id):
        await message.answer("⛔ Admin ruxsati kerak.")
        return
    title = (message.text or "").strip()
    if not title or len(title) > 255:
        await message.answer("Nom 1–255 belgi bo'lishi kerak.")
        return
    try:
        async with async_session() as session:
            direction = Direction(title=title)
            session.add(direction)
            await session.commit()
            direction_id = direction.id
    except IntegrityError:
        await message.answer("Bunday yo'nalish allaqachon mavjud. Boshqa nom kiriting.")
        return
    await _show_subjects(message, state, direction_id, edit=False)


@router.message(CatalogingStates.adding_subject, F.text)
async def add_subject(message: Message, state: FSMContext) -> None:
    if not message.from_user or not _is_admin(message.from_user.id):
        await message.answer("⛔ Admin ruxsati kerak.")
        return
    data = await state.get_data()
    direction_id = data.get("direction_id")
    title = (message.text or "").strip()
    if not direction_id or not title or len(title) > 255:
        await message.answer("Bo'lim nomi 1–255 belgi bo'lishi va mexanika tanlangan bo'lishi kerak.")
        return
    try:
        async with async_session() as session:
            subject = Subject(direction_id=direction_id, title=title)
            session.add(subject)
            await session.commit()
            subject_id = subject.id
    except IntegrityError:
        await message.answer("Bu mexanika yo'nalishida bunday bo'lim allaqachon mavjud.")
        return
    await _show_programs(message, state, subject_id, edit=False)


@router.message(CatalogingStates.adding_program, F.text)
async def add_program(message: Message, state: FSMContext) -> None:
    if not message.from_user or not _is_admin(message.from_user.id):
        await message.answer("⛔ Admin ruxsati kerak.")
        return
    data = await state.get_data()
    title = (message.text or "").strip()
    subject_id = data.get("subject_id")
    if not subject_id or not title or len(title) > 255:
        await message.answer("Dastur yoki mavzu nomi 1–255 belgi bo'lishi kerak.")
        return

    async with async_session() as session:
        subject = await session.get(Subject, subject_id)
        if subject is None:
            await state.clear()
            await message.answer("Bo'lim topilmadi. /catalog buyrug'ini qayta yuboring.")
            return
        program = Program(title=title, subject_id=subject_id)
        session.add(program)
        await session.commit()
        program_id = program.id

    saved = await _categorize(
        data["raw_content_id"],
        data["direction_id"],
        subject_id,
        program_id,
    )
    if not saved:
        await message.answer("Kontent saralanmadi. /catalog buyrug'ini qayta yuboring.")
        return
    await message.answer("✅ Kontent saralandi.")
    await _show_next(message, state, edit=False)


async def _categorize(
    raw_content_id: int,
    direction_id: int,
    subject_id: int,
    program_id: int | None = None,
) -> bool:
    try:
        async with async_session() as session:
            raw = await session.get(RawContent, raw_content_id)
            subject = await session.get(Subject, subject_id)
            program = (
                await session.get(Program, program_id)
                if program_id is not None
                else None
            )
            direction = await session.get(Direction, direction_id)
            if (
                raw is None
                or raw.status != "uncategorized"
                or subject is None
                or subject.direction_id != direction_id
                or (
                    program_id is not None
                    and (program is None or program.subject_id != subject_id)
                )
                or direction is None
            ):
                return False
            channel = await session.get(Channel, raw.channel_id)
            if channel is None:
                logger.error(
                    "Channel not found while categorizing raw content: raw_id=%s",
                    raw.id,
                )
                return False
            session.add(
                CategorizedContent(
                    raw_content_id=raw.id,
                    direction_id=direction_id,
                    subject_id=subject_id,
                    program_id=program.id if program is not None else None,
                    language_code=raw.language_code,
                )
            )
            raw.subject_category = subject.title
            raw.is_classified = True
            raw.status = "categorized"
            await sync_raw_content_catalog(session, raw, channel)
            await session.commit()
        return True
    except IntegrityError:
        return False


def _material_keyboard(
    items: list[tuple[int, str]],
    action: str,
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for item_id, title in items[:50]:
        builder.button(
            text=title[:60],
            callback_data=MaterialCallback(action=action, item_id=item_id).pack(),
        )
    builder.adjust(1)
    return builder.as_markup()


@router.message(Command("materials"))
async def list_material_directions(message: Message) -> None:
    async with async_session() as session:
        result = await session.execute(select(Direction).order_by(Direction.title))
        directions = [(item.id, item.title) for item in result.scalars()]
    if not directions:
        await message.answer("Hozircha kataloglangan materiallar yo'q.")
        return
    await message.answer(
        "Yo'nalishni tanlang:",
        reply_markup=_material_keyboard(directions, "direction"),
    )


@router.callback_query(MaterialCallback.filter())
async def browse_materials(
    callback: CallbackQuery,
    callback_data: MaterialCallback,
    bot: Bot,
) -> None:
    if callback_data.action == "direction":
        async with async_session() as session:
            result = await session.execute(
                select(Subject)
                .where(Subject.direction_id == callback_data.item_id)
                .order_by(Subject.title)
            )
            choices = [(item.id, item.title) for item in result.scalars()]
        if not choices:
            await callback.answer("Bu mexanika bo'limida materiallar yo'q.", show_alert=True)
            return
        text, action = "Bo'limni tanlang:", "subject"
    elif callback_data.action == "subject":
        async with async_session() as session:
            result = await session.execute(
                select(RawContent.id, RawContent.title, RawContent.text, RawContent.media_type)
                .join(
                    CategorizedContent,
                    CategorizedContent.raw_content_id == RawContent.id,
                )
                .where(CategorizedContent.subject_id == callback_data.item_id)
                .order_by(RawContent.message_id)
            )
            choices = [
                (
                    raw_id,
                    title
                    or next(
                        (line.strip() for line in (text or "").splitlines() if line.strip()),
                        "",
                    )
                    or media_type
                    or f"Telegram post {raw_id}",
                )
                for raw_id, title, text, media_type in result
            ]
        if not choices:
            await callback.answer("Bu bo'limda materiallar yo'q.", show_alert=True)
            return
        text, action = "Materialni tanlang:", "content"
    elif callback_data.action == "program":
        async with async_session() as session:
            result = await session.execute(
                select(RawContent.id, RawContent.text, RawContent.media_type)
                .join(CategorizedContent, CategorizedContent.raw_content_id == RawContent.id)
                .where(CategorizedContent.program_id == callback_data.item_id)
                .order_by(RawContent.message_id)
            )
            choices = [
                (
                    raw_id,
                    (text or "").replace("\n", " ").strip()
                    or (media_type or "Telegram xabari"),
                )
                for raw_id, text, media_type in result
            ]
        if not choices:
            await callback.answer("Bu dasturda materiallar yo'q.", show_alert=True)
            return
        text, action = "Materialni tanlang:", "content"
    elif callback_data.action == "content":
        async with async_session() as session:
            result = await session.execute(
                select(RawContent, Channel)
                .join(Channel, Channel.id == RawContent.channel_id)
                .join(CategorizedContent, CategorizedContent.raw_content_id == RawContent.id)
                .where(RawContent.id == callback_data.item_id)
            )
            row = result.one_or_none()
        if row is None:
            await callback.answer("Material topilmadi.", show_alert=True)
            return
        raw, channel = row
        await callback.answer()
        if channel.has_protected_content:
            await callback.message.answer(
                "Kanal ushbu kontentni nusxalashdan himoyalagan. Yuborish bekor qilindi."
            )
            return
        if raw.file_id and len(raw.text) <= 1024:
            try:
                if await _send_bot_file(bot, callback.from_user.id, raw):
                    return
            except TelegramBadRequest:
                logger.warning(
                    "Stored Bot API file_id rejected; falling back to source message copy "
                    "(chat_id=%s, message_id=%s)",
                    channel.telegram_chat_id,
                    raw.message_id,
                )
        try:
            await bot.copy_message(
                chat_id=callback.from_user.id,
                from_chat_id=channel.telegram_chat_id,
                message_id=raw.message_id,
            )
        except TelegramAPIError:
            logger.exception(
                "Could not deliver indexed channel message chat_id=%s message_id=%s",
                channel.telegram_chat_id,
                raw.message_id,
            )
            await callback.message.answer(
                "Telegram xabarni yubora olmadi. Botning manba kanalga kirish huquqini tekshiring."
            )
        return
    else:
        await callback.answer("Noma'lum amal.", show_alert=True)
        return

    await callback.message.edit_text(
        text,
        reply_markup=_material_keyboard(choices, action),
    )
    await callback.answer()


async def _send_bot_file(bot: Bot, chat_id: int, raw: RawContent) -> bool:
    caption = raw.text or None
    if raw.media_type == "photo":
        await bot.send_photo(chat_id, raw.file_id, caption=caption, parse_mode=None)
    elif raw.media_type == "video":
        await bot.send_video(chat_id, raw.file_id, caption=caption, parse_mode=None)
    elif raw.media_type == "document":
        await bot.send_document(chat_id, raw.file_id, caption=caption, parse_mode=None)
    elif raw.media_type == "audio":
        await bot.send_audio(chat_id, raw.file_id, caption=caption, parse_mode=None)
    elif raw.media_type == "animation":
        await bot.send_animation(chat_id, raw.file_id, caption=caption, parse_mode=None)
    elif raw.media_type == "voice":
        await bot.send_voice(chat_id, raw.file_id, caption=caption, parse_mode=None)
    elif raw.media_type == "video_note":
        await bot.send_video_note(chat_id, raw.file_id)
    else:
        return False
    return True


async def _observe_channel_post(message: Message) -> None:
    if not config.CHANNEL_ID:
        logger.error("CHANNEL_ID is not configured; channel post was not indexed.")
        return
    if message.chat.id != config.CHANNEL_ID:
        return
    indexed = extract_bot_message(message)
    if indexed.media_type == "document":
        file_name = indexed.media_metadata.get("file_name")
        mime_type = indexed.media_metadata.get("mime_type")
        file_size = indexed.media_metadata.get("file_size")
        if indexed.has_protected_content:
            indexed = replace(indexed, document_text_status="protected")
        elif not is_supported_document(file_name, mime_type):
            indexed = replace(indexed, document_text_status="unsupported_format")
        else:
            try:
                extracted_text, status = await extract_bot_document_text(
                    message.bot,
                    indexed.file_id or "",
                    file_name,
                    mime_type,
                    file_size if isinstance(file_size, int) else None,
                )
            except Exception:
                logger.exception(
                    "Document text extraction failed: channel_id=%s message_id=%s",
                    indexed.telegram_chat_id,
                    indexed.message_id,
                )
                indexed = replace(indexed, document_text_status="failed")
            else:
                indexed = replace(
                    indexed,
                    extracted_text=extracted_text,
                    document_text_status=status,
                )
    grouping = await library_grouping.group_upload(
        {
            "msg_id": indexed.message_id,
            "title": indexed.title,
            "text": indexed.text,
            "file_name": indexed.media_metadata.get("file_name"),
            "extracted_text": indexed.extracted_text,
        }
    )
    indexed = replace(
        indexed,
        media_metadata={
            **indexed.media_metadata,
            "library_grouping": grouping,
        },
    )
    await store_indexed_message(indexed)


@router.channel_post()
async def observe_channel_post(message: Message) -> None:
    await _observe_channel_post(message)


@router.edited_channel_post()
async def observe_edited_channel_post(message: Message) -> None:
    await _observe_channel_post(message)
