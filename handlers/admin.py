from __future__ import annotations

import asyncio
from html import escape
import logging
import re

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from config import config
from database.engine import async_session
from database.models import (
    Book,
    BookTranslation,
    Category,
    CategoryTranslation,
    CategoryType,
    MissingResourceRequest,
    MissingResourceStatus,
    Program,
    User,
)
from services.admin_utils import build_channel_post_caption, build_material_caption, is_admin_user
from services.broadcast import send_broadcast
from services.program_utils import parse_program_links
from services.missing_resources import release_claim
from states.states import AdminStates

router = Router(name="admin")
logger = logging.getLogger(__name__)
LOCAL_ADMIN_URL = config.LOCAL_ADMIN_PUBLIC_URL


def _build_admin_menu_markup() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text="🗂 Yo'nalishlar", callback_data="admin:list_directions")
    builder.button(text="🧠 Fanlar", callback_data="admin:list_subjects")
    builder.button(text="📚 Kitob qo'shish", callback_data="admin:add_book")
    builder.button(text="💻 Dasturlar", callback_data="admin:list_programs")
    builder.button(text="📄 Materiallar", callback_data="admin:list_materials")
    builder.button(text="📣 Broadcast", callback_data="admin:broadcast")
    builder.button(text="📊 Statistika", callback_data="admin:stats")
    builder.button(text="🌐 Web adminni ochish", url=LOCAL_ADMIN_URL)
    builder.adjust(2, 2, 2, 1, 1)
    return builder.as_markup()


def _build_language_keyboard(callback_prefix: str) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for language_code, language_name in config.SUPPORTED_LANGUAGES.items():
        builder.button(
            text=language_name,
            callback_data=f"{callback_prefix}:{language_code}",
        )
    builder.button(text="⬅️ Orqaga", callback_data="admin:back_to_menu")
    builder.adjust(1)
    return builder.as_markup()


async def _auto_delete_message(message: Message, delay: float = 5.0) -> None:
    await asyncio.sleep(delay)
    try:
        await message.delete()
    except Exception:
        pass


def _normalize_slug(value: str, max_len: int = 50) -> str:
    slug = value.strip().lower()
    slug = re.sub(r"[^a-z0-9\s_-]", "", slug, flags=re.UNICODE)
    slug = re.sub(r"[\s_]+", "_", slug).strip("_")
    return slug[:max_len] or "category"


async def _ensure_unique_slug(base_title: str) -> str:
    raw_slug = _normalize_slug(base_title)
    candidate = raw_slug
    suffix = 1
    while True:
        async with async_session() as session:
            existing = await session.execute(
                select(Category.id).where(Category.slug == candidate)
            )
            if existing.scalar_one_or_none() is None:
                return candidate
        candidate = f"{raw_slug}_{suffix}"
        suffix += 1


def admin_required(user_id: int) -> bool:
    return is_admin_user(user_id, config.ADMIN_IDS)


async def _get_subjects_for_menu() -> list[Category]:
    async with async_session() as session:
        result = await session.execute(
            select(Category).where(Category.category_type == CategoryType.SUBJECT)
        )
        return result.scalars().all()


async def _get_directions_for_menu() -> list[Category]:
    async with async_session() as session:
        result = await session.execute(
            select(Category).where(Category.category_type == CategoryType.DIRECTION)
        )
        return result.scalars().all()


async def _get_materials_for_admin() -> list[BookTranslation]:
    async with async_session() as session:
        result = await session.execute(select(BookTranslation).order_by(BookTranslation.id.desc()))
        return result.scalars().all()


async def _get_programs_for_admin() -> list[Program]:
    async with async_session() as session:
        result = await session.execute(select(Program).order_by(Program.title))
        return result.scalars().all()


@router.message(Command("myid"))
async def myid(message: Message):
    await message.answer(f"Your Telegram ID: <code>{message.from_user.id}</code>")


@router.message(Command("admin"))
async def admin_main(message: Message, state: FSMContext):
    if not admin_required(message.from_user.id):
        await message.answer("⛔ Siz admin emassiz.")
        return

    await state.set_state(AdminStates.menu)
    await message.answer(
        "<b>🛠 Admin panel</b>\n\n"
        "Yo'nalishlar, fanlar, kitoblar va dasturlarni boshqaring.",
        reply_markup=_build_admin_menu_markup(),
    )


@router.callback_query(F.data == "admin:back_to_menu")
async def admin_back_to_menu(callback: CallbackQuery, state: FSMContext):
    if not admin_required(callback.from_user.id):
        await callback.answer("Admin emas", show_alert=True)
        return

    state_data = await state.get_data()
    missing_request_id = state_data.get("missing_request_id")
    if isinstance(missing_request_id, int):
        await release_claim(missing_request_id, callback.from_user.id)

    await state.set_state(AdminStates.menu)
    await callback.message.edit_text(
        "<b>🛠 Admin panel</b>\n\n"
        "Yo'nalishlar, fanlar, kitoblar va dasturlarni boshqaring.",
        reply_markup=_build_admin_menu_markup(),
    )
    await callback.answer()


@router.callback_query(F.data == "admin:list_programs")
async def list_programs_admin(callback: CallbackQuery):
    if not admin_required(callback.from_user.id):
        await callback.answer("Admin emas", show_alert=True)
        return

    programs = await _get_programs_for_admin()
    builder = InlineKeyboardBuilder()
    for program in programs[:50]:
        builder.button(
            text=program.title[:60],
            callback_data=f"admin:program:{program.id}",
        )
    builder.button(text="➕ Dastur qo'shish", callback_data="admin:add_program")
    builder.button(text="⬅️ Orqaga", callback_data="admin:back_to_menu")
    builder.adjust(1)
    await callback.message.edit_text(
        "<b>💻 Dasturlar</b>\n\nDastur qo'shish yoki tahrirlash uchun tanlang:",
        reply_markup=builder.as_markup(),
    )
    await callback.answer()


@router.callback_query(F.data == "admin:add_program")
async def add_program_start(callback: CallbackQuery, state: FSMContext):
    if not admin_required(callback.from_user.id):
        await callback.answer("Admin emas", show_alert=True)
        return

    await state.clear()
    await state.set_state(AdminStates.add_program_title)
    await callback.message.edit_text(
        "<b>💻 Dastur nomini kiriting:</b>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="⬅️ Orqaga", callback_data="admin:list_programs")],
        ]),
    )
    await callback.answer()


@router.message(AdminStates.add_program_title)
async def add_program_title(message: Message, state: FSMContext):
    title = (message.text or "").strip()
    if not title:
        await message.answer("Dastur nomi bo'sh bo'lmasligi kerak.")
        return
    if len(title) > 255:
        await message.answer("Dastur nomi 255 belgidan oshmasligi kerak.")
        return

    await state.update_data(program_title=title)
    await state.set_state(AdminStates.add_program_description)
    await message.answer(
        "<b>Dastur haqida qisqacha ma'lumot kiriting</b> (bo'sh qoldirish uchun - yuboring):"
    )


@router.message(AdminStates.add_program_description)
async def add_program_description(message: Message, state: FSMContext):
    description = (message.text or "").strip()
    if not description:
        await message.answer("Ma'lumot bo'sh. Bo'sh qoldirish uchun - yuboring.")
        return

    await state.update_data(program_description=None if description == "-" else description)
    await state.set_state(AdminStates.add_program_guide)
    await message.answer(
        "<b>Dastur qo'llanmasini kiriting</b> (bo'sh qoldirish uchun - yuboring):"
    )


@router.message(AdminStates.add_program_guide)
async def add_program_guide(message: Message, state: FSMContext):
    guide = (message.text or "").strip()
    if not guide:
        await message.answer("Qo'llanma bo'sh. Bo'sh qoldirish uchun - yuboring.")
        return

    await state.update_data(program_guide=None if guide == "-" else guide)
    await state.set_state(AdminStates.add_program_links)
    await message.answer(
        "<b>Havolalarni yuboring</b>, har birini yangi qatordan.\n"
        "Ixtiyoriy ko'rinish: <code>Nomi | https://example.com</code>\n"
        "Havola bo'lmasa - yuboring."
    )


@router.message(AdminStates.add_program_links)
async def save_new_program(message: Message, state: FSMContext):
    raw_links = (message.text or "").strip()
    if not raw_links:
        await message.answer("Havola bo'lmasa - yuboring.")
        return

    links = None
    if raw_links != "-":
        try:
            parsed_links = parse_program_links(raw_links)
        except ValueError:
            await message.answer("Har bir havola http:// yoki https:// bilan boshlanishi kerak.")
            return
        links = "\n".join(f"{label} | {url}" for label, url in parsed_links)

    data = await state.get_data()
    async with async_session() as session:
        program = Program(
            title=data["program_title"],
            description=data.get("program_description"),
            guide=data.get("program_guide"),
            links=links,
        )
        session.add(program)
        await session.commit()

    await state.clear()
    await message.answer(f"✅ Dastur qo'shildi: <b>{escape(data['program_title'])}</b>")


@router.callback_query(F.data.startswith("admin:program:"))
async def manage_program_admin(callback: CallbackQuery):
    if not admin_required(callback.from_user.id):
        await callback.answer("Admin emas", show_alert=True)
        return

    program_id = int(callback.data.rsplit(":", maxsplit=1)[-1])
    async with async_session() as session:
        program = await session.get(Program, program_id)
    if program is None:
        await callback.answer("Dastur topilmadi", show_alert=True)
        return

    builder = InlineKeyboardBuilder()
    builder.button(text="✏️ Nomini tahrirlash", callback_data=f"admin:edit_program:title:{program.id}")
    builder.button(text="📝 Ma'lumotni tahrirlash", callback_data=f"admin:edit_program:description:{program.id}")
    builder.button(text="📖 Qo'llanmani tahrirlash", callback_data=f"admin:edit_program:guide:{program.id}")
    builder.button(text="🔗 Havolalarni tahrirlash", callback_data=f"admin:edit_program:links:{program.id}")
    builder.button(text="🗑 Dastur o'chirish", callback_data=f"admin:delete_program:{program.id}")
    builder.button(text="⬅️ Orqaga", callback_data="admin:list_programs")
    builder.adjust(1)
    await callback.message.edit_text(
        f"<b>💻 {escape(program.title)}</b>\n\n"
        f"<b>Ma'lumot:</b>\n{escape(program.description or 'Kiritilmagan')}\n\n"
        f"<b>Qo'llanma:</b>\n{escape(program.guide or 'Kiritilmagan')}\n\n"
        f"<b>Havolalar:</b>\n{escape(program.links or 'Kiritilmagan')}",
        reply_markup=builder.as_markup(),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("admin:edit_program:"))
async def edit_program_field_start(callback: CallbackQuery, state: FSMContext):
    if not admin_required(callback.from_user.id):
        await callback.answer("Admin emas", show_alert=True)
        return

    try:
        _, _, field_name, program_id = callback.data.split(":")
        program_id = int(program_id)
    except ValueError:
        await callback.answer("Tahrirlash ma'lumoti noto'g'ri", show_alert=True)
        return

    if field_name not in {"title", "description", "guide", "links"}:
        await callback.answer("Noma'lum maydon", show_alert=True)
        return

    prompts = {
        "title": "Yangi dastur nomini kiriting:",
        "description": "Yangi ma'lumotni yuboring. O'chirish uchun - yuboring:",
        "guide": "Yangi qo'llanmani yuboring. O'chirish uchun - yuboring:",
        "links": "Havolalarni yangi qatordan yuboring. O'chirish uchun - yuboring.",
    }
    await state.set_state(AdminStates.edit_program_field)
    await state.update_data(edit_program_id=program_id, edit_program_field=field_name)
    await callback.message.edit_text(
        f"<b>{prompts[field_name]}</b>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="⬅️ Orqaga", callback_data=f"admin:program:{program_id}")],
        ]),
    )
    await callback.answer()


@router.message(AdminStates.edit_program_field)
async def save_program_field(message: Message, state: FSMContext):
    value = (message.text or "").strip()
    data = await state.get_data()
    field_name = data["edit_program_field"]
    if not value:
        await message.answer("Qiymat bo'sh. O'chirish uchun - yuboring.")
        return
    if field_name == "title" and value == "-":
        await message.answer("Dastur nomini bo'sh qoldirib bo'lmaydi.")
        return
    if field_name == "title" and len(value) > 255:
        await message.answer("Dastur nomi 255 belgidan oshmasligi kerak.")
        return

    if field_name == "links":
        if value == "-":
            value = None
        else:
            try:
                parsed_links = parse_program_links(value)
            except ValueError:
                await message.answer("Har bir havola http:// yoki https:// bilan boshlanishi kerak.")
                return
            value = "\n".join(f"{label} | {url}" for label, url in parsed_links)
    elif value == "-":
        value = None

    async with async_session() as session:
        program = await session.get(Program, data["edit_program_id"])
        if program is None:
            await message.answer("Dastur topilmadi.")
            await state.clear()
            return
        setattr(program, field_name, value)
        await session.commit()

    await state.clear()
    await message.answer("✅ Dastur ma'lumoti yangilandi.")


@router.callback_query(F.data.startswith("admin:delete_program:"))
async def delete_program_admin(callback: CallbackQuery):
    if not admin_required(callback.from_user.id):
        await callback.answer("Admin emas", show_alert=True)
        return

    program_id = int(callback.data.rsplit(":", maxsplit=1)[-1])
    async with async_session() as session:
        program = await session.get(Program, program_id)
        if program is None:
            await callback.answer("Dastur topilmadi", show_alert=True)
            return
        await session.delete(program)
        await session.commit()

    await callback.message.edit_text("✅ Dastur o'chirildi.")
    await callback.answer()


@router.callback_query(F.data == "admin:list_directions")
async def list_directions(callback: CallbackQuery):
    if not admin_required(callback.from_user.id):
        await callback.answer("Admin emas", show_alert=True)
        return

    dirs = await _get_directions_for_menu()
    builder = InlineKeyboardBuilder()
    for item in dirs:
        label = item.slug or item.id
        builder.button(text=str(label), callback_data=f"admin:direction:{item.id}")
    builder.button(text="➕ Yangi yo'nalish", callback_data="admin:add_direction")
    builder.button(text="⬅️ Orqaga", callback_data="admin:back_to_menu")
    builder.adjust(1)

    await callback.message.edit_text("<b>🗂 Yo'nalishlar</b>", reply_markup=builder.as_markup())
    await callback.answer()


@router.callback_query(F.data == "admin:add_direction")
async def add_direction_start(callback: CallbackQuery, state: FSMContext):
    await state.set_state(AdminStates.add_direction_title)
    await callback.message.edit_text(
        "<b>🗂 Yangi yo'nalish nomini yuboring:</b>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="⬅️ Orqaga", callback_data="admin:back_to_menu")],
        ]),
    )
    await callback.answer()


@router.message(AdminStates.add_direction_title)
async def save_direction(message: Message, state: FSMContext):
    title = (message.text or "").strip()
    if not title:
        await message.answer("Yo'nalish nomi bo'sh bo'lmasligi kerak.")
        return

    slug = await _ensure_unique_slug(title)
    try:
        async with async_session() as session:
            direction = Category(
                slug=slug,
                category_type=CategoryType.DIRECTION,
                parent_id=None,
            )
            session.add(direction)
            await session.flush()
            session.add(
                CategoryTranslation(
                    category_id=direction.id,
                    language_code="uz_latn",
                    name=title,
                )
            )
            await session.commit()
    except IntegrityError:
        await message.answer("⚠️ Bu yo'nalish allaqachon mavjud. Boshqa nom kiriting.")
        return

    added_message = await message.answer(
        f"✅ Yo'nalish qo'shildi: <b>{title}</b>\n\n"
        "Yana boshqa yo'nalish qo'shishingiz mumkin."
    )
    asyncio.create_task(_auto_delete_message(added_message, delay=10.0))
    await state.clear()


@router.callback_query(F.data.startswith("admin:direction:"))
async def direction_manage(callback: CallbackQuery):
    direction_id = int(callback.data.split(":")[-1])
    async with async_session() as session:
        direction = await session.get(Category, direction_id)
    if direction is None:
        await callback.answer("Yo'nalish topilmadi", show_alert=True)
        return

    markup = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✏️ Edit", callback_data=f"admin:edit_direction:{direction.id}")],
        [InlineKeyboardButton(text="🗑 Delete", callback_data=f"admin:delete_direction:{direction.id}")],
        [InlineKeyboardButton(text="⬅️ Orqaga", callback_data="admin:back_to_menu")],
    ])
    await callback.message.edit_text(
        f"<b>🗂 {direction.slug}</b>\n\n"
        "Boshqaruv uchun tanlang:",
        reply_markup=markup,
    )
    await callback.answer()


@router.callback_query(F.data.startswith("admin:edit_direction:"))
async def edit_direction_start(callback: CallbackQuery, state: FSMContext):
    direction_id = int(callback.data.split(":")[-1])
    await state.update_data(edit_direction_id=direction_id)
    await state.set_state(AdminStates.add_direction_title)
    await callback.message.edit_text(
        "<b>✏️ Yangi yo'nalish nomini yuboring:</b>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="⬅️ Orqaga", callback_data="admin:back_to_menu")],
        ]),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("admin:delete_direction:"))
async def delete_direction(callback: CallbackQuery):
    direction_id = int(callback.data.split(":")[-1])
    async with async_session() as session:
        direction = await session.get(Category, direction_id)
        if direction:
            await session.delete(direction)
            await session.commit()
    status_message = await callback.message.edit_text("✅ Yo'nalish o'chirildi.")
    asyncio.create_task(_auto_delete_message(status_message, delay=6.0))
    await callback.answer()


@router.callback_query(F.data == "admin:list_subjects")
async def list_subjects(callback: CallbackQuery):
    if not admin_required(callback.from_user.id):
        await callback.answer("Admin emas", show_alert=True)
        return

    subjects = await _get_subjects_for_menu()
    builder = InlineKeyboardBuilder()
    for item in subjects:
        builder.button(text=item.slug, callback_data=f"admin:subject:{item.id}")
    builder.button(text="➕ Yangi fan", callback_data="admin:add_subject")
    builder.button(text="⬅️ Orqaga", callback_data="admin:back_to_menu")
    builder.adjust(1)
    await callback.message.edit_text("<b>🧠 Fanlar</b>", reply_markup=builder.as_markup())
    await callback.answer()


@router.callback_query(F.data == "admin:add_subject")
async def add_subject_start(callback: CallbackQuery, state: FSMContext):
    directions = await _get_directions_for_menu()
    builder = InlineKeyboardBuilder()
    for item in directions:
        builder.button(text=item.slug, callback_data=f"admin:subject_parent:{item.id}")
    if not directions:
        builder.button(text="❌ Yo'nalish yo'q", callback_data="admin:no_direction")
    builder.button(text="⬅️ Orqaga", callback_data="admin:back_to_menu")
    builder.adjust(1)

    await state.set_state(AdminStates.add_subject_parent)
    await callback.message.edit_text(
        "<b>🧠 Yangi fan uchun yo'nalishni tanlang:</b>",
        reply_markup=builder.as_markup(),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("admin:subject_parent:"))
async def add_subject_parent(callback: CallbackQuery, state: FSMContext):
    parent_id = int(callback.data.split(":")[-1])
    await state.update_data(parent_category_id=parent_id)
    await state.set_state(AdminStates.add_subject_title)
    await callback.message.edit_text("<b>🧠 Fan nomini kiriting:</b>")
    await callback.answer()


@router.message(AdminStates.add_subject_title)
async def add_subject_title(message: Message, state: FSMContext):
    title = (message.text or "").strip()
    if not title:
        await message.answer("Fan nomi bo'sh bo'lmasligi kerak.")
        return

    data = await state.get_data()
    parent_category_id = data.get("parent_category_id")
    async with async_session() as session:
        parent = await session.get(Category, parent_category_id)
        if parent is None:
            await message.answer("⚠️ Yo'nalish topilmadi.")
            await state.clear()
            return

    slug = await _ensure_unique_slug(title)
    try:
        async with async_session() as session:
            subject = Category(
                slug=slug,
                category_type=CategoryType.SUBJECT,
                parent_id=parent_category_id,
            )
            session.add(subject)
            await session.flush()
            session.add(CategoryTranslation(category_id=subject.id, language_code="uz_latn", name=title))
            await session.commit()
    except IntegrityError:
        logger.exception("Failed to save subject under parent category %s", parent_category_id)
        await message.answer("⚠️ Fanni saqlashda xatolik yuz berdi. Iltimos, qayta urinib ko'ring.")
        return

    added_message = await message.answer(f"✅ Fan qo'shildi: <b>{title}</b>")
    asyncio.create_task(_auto_delete_message(added_message, delay=6.0))
    await state.clear()


@router.callback_query(F.data.startswith("admin:subject:"))
async def subject_manage(callback: CallbackQuery):
    subject_id = int(callback.data.split(":")[-1])
    async with async_session() as session:
        subject = await session.get(Category, subject_id)
    if subject is None:
        await callback.answer("Fan topilmadi", show_alert=True)
        return

    markup = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✏️ Edit", callback_data=f"admin:edit_subject:{subject.id}")],
        [InlineKeyboardButton(text="🗑 Delete", callback_data=f"admin:delete_subject:{subject.id}")],
        [InlineKeyboardButton(text="⬅️ Orqaga", callback_data="admin:back_to_menu")],
    ])
    await callback.message.edit_text(
        f"<b>🧠 {subject.slug}</b>\n\nBoshqaruv uchun tanlang:",
        reply_markup=markup,
    )
    await callback.answer()


@router.callback_query(F.data.startswith("admin:edit_subject:"))
async def edit_subject_start(callback: CallbackQuery, state: FSMContext):
    subject_id = int(callback.data.split(":")[-1])
    await state.update_data(edit_subject_id=subject_id)
    await state.set_state(AdminStates.add_subject_title)
    await callback.message.edit_text(
        "<b>✏️ Yangi fan nomini yuboring:</b>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="⬅️ Orqaga", callback_data="admin:back_to_menu")],
        ]),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("admin:delete_subject:"))
async def delete_subject(callback: CallbackQuery):
    subject_id = int(callback.data.split(":")[-1])
    async with async_session() as session:
        subject = await session.get(Category, subject_id)
        if subject:
            await session.delete(subject)
            await session.commit()
    status_message = await callback.message.edit_text("✅ Fan o'chirildi.")
    asyncio.create_task(_auto_delete_message(status_message, delay=6.0))
    await callback.answer()


@router.callback_query(F.data == "admin:list_materials")
async def list_materials(callback: CallbackQuery):
    if not admin_required(callback.from_user.id):
        await callback.answer("Admin emas", show_alert=True)
        return

    materials = await _get_materials_for_admin()
    if not materials:
        await callback.message.edit_text("📭 Hozircha materiallar yo'q.")
        await callback.answer()
        return

    builder = InlineKeyboardBuilder()
    for item in materials[:20]:
        label = item.title[:30] + ("..." if len(item.title) > 30 else "")
        builder.button(text=label, callback_data=f"admin:material:{item.id}")
    builder.button(text="⬅️ Orqaga", callback_data="admin:back_to_menu")
    builder.adjust(1)

    await callback.message.edit_text(
        "<b>📄 Materiallar ro'yxati</b>\n\nTanlang:",
        reply_markup=builder.as_markup(),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("admin:material:"))
async def material_manage(callback: CallbackQuery):
    if not admin_required(callback.from_user.id):
        await callback.answer("Admin emas", show_alert=True)
        return

    material_id = int(callback.data.split(":")[-1])
    async with async_session() as session:
        material = await session.get(BookTranslation, material_id)

    if material is None:
        await callback.answer("Material topilmadi", show_alert=True)
        return

    async with async_session() as session:
        book = await session.get(Book, material.book_id)
        category = await session.get(Category, book.category_id) if book else None

    markup = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✏️ Nomini tahrirlash", callback_data=f"admin:edit_material:{material.id}")],
        [InlineKeyboardButton(text="🌐 Tilini o'zgartirish", callback_data=f"admin:edit_material_language:{material.id}")],
        [InlineKeyboardButton(text="✍️ Muallifni tahrirlash", callback_data=f"admin:edit_material_author:{material.id}")],
        [InlineKeyboardButton(text="📎 Fayl yoki URL ni almashtirish", callback_data=f"admin:edit_material_resource:{material.id}")],
        [InlineKeyboardButton(text="🗂 Fanini o'zgartirish", callback_data=f"admin:edit_material_category:{material.id}")],
        [InlineKeyboardButton(text="🗑 Delete", callback_data=f"admin:delete_material:{material.id}")],
        [InlineKeyboardButton(text="📢 Kanalga yuborish", callback_data=f"admin:publish_material:{material.id}")],
        [InlineKeyboardButton(text="⬅️ Orqaga", callback_data="admin:back_to_menu")],
    ])

    await callback.message.edit_text(
        f"<b>📚 {material.title}</b>\n\n"
        f"<b>Til:</b> {material.language_code}\n"
        f"<b>Fan:</b> {category.slug if category else '-'}\n"
        f"<b>Muallif:</b> {material.author or '-'}\n"
        f"<b>Fayl:</b> {material.file_id or 'URL'}\n"
        f"<b>URL:</b> {material.channel_post_url or '-'}",
        reply_markup=markup,
    )
    await callback.answer()


@router.callback_query(F.data.startswith("admin:edit_material_author:"))
async def edit_material_author_start(callback: CallbackQuery, state: FSMContext):
    if not admin_required(callback.from_user.id):
        await callback.answer("Admin emas", show_alert=True)
        return

    material_id = int(callback.data.rsplit(":", maxsplit=1)[-1])
    async with async_session() as session:
        material = await session.get(BookTranslation, material_id)
    if material is None:
        await callback.answer("Kitob topilmadi", show_alert=True)
        return

    await state.set_state(AdminStates.edit_book_author)
    await state.update_data(edit_material_id=material_id)
    await callback.message.edit_text(
        "<b>✍️ Yangi muallif nomini yuboring.</b>\n"
        "Muallifni o'chirish uchun <code>-</code> yuboring.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="⬅️ Orqaga", callback_data=f"admin:material:{material_id}")],
        ]),
    )
    await callback.answer()


@router.message(AdminStates.edit_book_author)
async def save_material_author(message: Message, state: FSMContext):
    author_input = (message.text or "").strip()
    if not author_input:
        await message.answer("Muallif nomi bo'sh. O'chirish uchun - yuboring.")
        return

    data = await state.get_data()
    async with async_session() as session:
        material = await session.get(BookTranslation, data["edit_material_id"])
        if material is None:
            await message.answer("Kitob topilmadi.")
            await state.clear()
            return
        material.author = None if author_input == "-" else author_input
        await session.commit()

    await state.clear()
    await message.answer("✅ Kitob muallifi yangilandi.")


@router.callback_query(F.data.startswith("admin:edit_material_resource:"))
async def edit_material_resource_start(callback: CallbackQuery, state: FSMContext):
    if not admin_required(callback.from_user.id):
        await callback.answer("Admin emas", show_alert=True)
        return

    material_id = int(callback.data.rsplit(":", maxsplit=1)[-1])
    async with async_session() as session:
        material = await session.get(BookTranslation, material_id)
    if material is None:
        await callback.answer("Kitob topilmadi", show_alert=True)
        return

    await state.set_state(AdminStates.edit_book_resource)
    await state.update_data(edit_material_id=material_id)
    await callback.message.edit_text(
        "<b>📎 Yangi kitob faylini yuboring</b> yoki kanal postining URL manzilini kiriting.\n"
        "Hozirgi fayl/URL ni saqlab qolish uchun <code>/skip</code> yuboring.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="⬅️ Orqaga", callback_data=f"admin:material:{material_id}")],
        ]),
    )
    await callback.answer()


@router.message(
    AdminStates.edit_book_resource,
    F.content_type.in_({"document", "text"}),
)
async def save_material_resource(message: Message, state: FSMContext):
    if message.text and message.text.strip() == "/skip":
        await state.clear()
        await message.answer("O'zgarish bekor qilindi; mavjud fayl/URL saqlandi.")
        return

    if message.document:
        file_id = message.document.file_id
        channel_url = None
    elif message.text and message.text.strip().startswith(("http://", "https://")):
        file_id = None
        channel_url = message.text.strip()
    else:
        await message.answer("Faqat fayl yoki http(s) URL yuboring.")
        return

    data = await state.get_data()
    async with async_session() as session:
        material = await session.get(BookTranslation, data["edit_material_id"])
        if material is None:
            await message.answer("Kitob topilmadi.")
            await state.clear()
            return
        material.file_id = file_id
        material.channel_post_url = channel_url
        await session.commit()

    await state.clear()
    await message.answer("✅ Kitob fayli yoki URL manzili yangilandi.")


@router.callback_query(F.data.startswith("admin:edit_material_category:"))
async def edit_material_category_start(callback: CallbackQuery):
    if not admin_required(callback.from_user.id):
        await callback.answer("Admin emas", show_alert=True)
        return

    material_id = int(callback.data.rsplit(":", maxsplit=1)[-1])
    async with async_session() as session:
        material = await session.get(BookTranslation, material_id)
        if material is None:
            await callback.answer("Kitob topilmadi", show_alert=True)
            return
        book = await session.get(Book, material.book_id)
        if book is None:
            await callback.answer("Kitob yozuvi topilmadi", show_alert=True)
            return

    subjects = await _get_subjects_for_menu()
    builder = InlineKeyboardBuilder()
    for subject in subjects:
        builder.button(
            text=subject.slug,
            callback_data=f"admin:set_material_category:{material_id}:{subject.id}",
        )
    builder.button(
        text="⬅️ Orqaga",
        callback_data=f"admin:material:{material_id}",
    )
    builder.adjust(1)
    await callback.message.edit_text(
        "<b>🗂 Kitob tegishli bo'lgan fanni tanlang:</b>",
        reply_markup=builder.as_markup(),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("admin:set_material_category:"))
async def set_material_category(callback: CallbackQuery):
    if not admin_required(callback.from_user.id):
        await callback.answer("Admin emas", show_alert=True)
        return

    try:
        _, _, _, material_id, category_id = callback.data.split(":")
        material_id = int(material_id)
        category_id = int(category_id)
    except ValueError:
        await callback.answer("Fan tanlash ma'lumoti noto'g'ri", show_alert=True)
        return

    async with async_session() as session:
        material = await session.get(BookTranslation, material_id)
        category = await session.get(Category, category_id)
        if material is None or category is None or category.category_type != CategoryType.SUBJECT:
            await callback.answer("Kitob yoki fan topilmadi", show_alert=True)
            return
        book = await session.get(Book, material.book_id)
        if book is None:
            await callback.answer("Kitob yozuvi topilmadi", show_alert=True)
            return
        book.category_id = category.id
        await session.commit()

    await callback.message.edit_text(f"✅ Kitob fani yangilandi: <b>{category.slug}</b>")
    await callback.answer()


@router.callback_query(F.data.startswith("admin:edit_material_language:"))
async def edit_material_language_start(callback: CallbackQuery):
    if not admin_required(callback.from_user.id):
        await callback.answer("Admin emas", show_alert=True)
        return

    material_id = callback.data.rsplit(":", maxsplit=1)[-1]
    async with async_session() as session:
        material = await session.get(BookTranslation, int(material_id))
    if material is None:
        await callback.answer("Material topilmadi", show_alert=True)
        return

    await callback.message.edit_text(
        f"<b>🌐 Kitob tilini tanlang</b>\n\nJoriy til: "
        f"<b>{config.SUPPORTED_LANGUAGES.get(material.language_code, material.language_code)}</b>",
        reply_markup=_build_language_keyboard(
            f"admin:set_material_language:{material.id}"
        ),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("admin:set_material_language:"))
async def set_material_language(callback: CallbackQuery):
    if not admin_required(callback.from_user.id):
        await callback.answer("Admin emas", show_alert=True)
        return

    try:
        prefix, action, material_id, language_code = callback.data.split(":")
        if prefix != "admin" or action != "set_material_language":
            raise ValueError("Unexpected callback data")
        material_id_int = int(material_id)
    except (AttributeError, ValueError):
        await callback.answer("Til tanlash ma'lumoti noto'g'ri", show_alert=True)
        return

    if language_code not in config.SUPPORTED_LANGUAGES:
        await callback.answer("Noma'lum til tanlandi", show_alert=True)
        return

    async with async_session() as session:
        material = await session.get(BookTranslation, material_id_int)
        if material is None:
            await callback.answer("Material topilmadi", show_alert=True)
            return

        material.language_code = language_code
        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()
            await callback.answer(
                "Bu kitobning tanlangan tildagi tarjimasi allaqachon mavjud.",
                show_alert=True,
            )
            return

    await callback.message.edit_text(
        f"✅ Kitob tili yangilandi: "
        f"<b>{config.SUPPORTED_LANGUAGES[language_code]}</b>"
    )
    await callback.answer()


@router.callback_query(F.data.startswith("admin:edit_material:"))
async def edit_material_start(callback: CallbackQuery, state: FSMContext):
    if not admin_required(callback.from_user.id):
        await callback.answer("Admin emas", show_alert=True)
        return

    material_id = int(callback.data.split(":")[-1])
    async with async_session() as session:
        material = await session.get(BookTranslation, material_id)
    if material is None:
        await callback.answer("Material topilmadi", show_alert=True)
        return

    await state.update_data(edit_material_id=material.id)
    await state.set_state(AdminStates.add_book_title)
    await callback.message.edit_text(
        f"<b>✏️ Materialni yangilang</b>\n\nJoriy nom: {material.title}\n\nYangi nomni yuboring:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="⬅️ Orqaga", callback_data="admin:back_to_menu")],
        ]),
    )
    await callback.answer()


@router.message(AdminStates.add_book_title)
async def update_material_title(message: Message, state: FSMContext):
    data = await state.get_data()
    if "edit_material_id" in data:
        material_id = data["edit_material_id"]
        title = (message.text or "").strip()
        if not title:
            await message.answer("Nom bo'sh bo'lmasligi kerak.")
            return

        async with async_session() as session:
            material = await session.get(BookTranslation, material_id)
            if material:
                material.title = title
                await session.commit()

        updated_message = await message.answer(f"✅ Material nomi yangilandi: <b>{title}</b>")
        asyncio.create_task(_auto_delete_message(updated_message, delay=6.0))
        await state.clear()
        return

    title = (message.text or "").strip()
    if not title:
        await message.answer("Kitob nomi bo'sh bo'lmasligi kerak.")
        return

    await state.update_data(title=title)
    await state.set_state(AdminStates.add_book_author)
    await message.answer("<b>✍️ Muallifni kiriting</b> (ixtiyoriy):")


@router.callback_query(F.data.startswith("admin:delete_material:"))
async def delete_material(callback: CallbackQuery):
    material_id = int(callback.data.split(":")[-1])
    async with async_session() as session:
        material = await session.get(BookTranslation, material_id)
        if material:
            await session.delete(material)
            await session.commit()
    status_message = await callback.message.edit_text("✅ Material o'chirildi.")
    asyncio.create_task(_auto_delete_message(status_message, delay=6.0))
    await callback.answer()


@router.callback_query(F.data.startswith("admin:publish_material:"))
async def publish_material_to_channel(callback: CallbackQuery):
    material_id = int(callback.data.split(":")[-1])
    async with async_session() as session:
        material = await session.get(BookTranslation, material_id)
        if material is None:
            await callback.answer("Material topilmadi", show_alert=True)
            return
        book = await session.get(Book, material.book_id)
        category = await session.get(Category, book.category_id) if book else None

    caption = build_channel_post_caption(
        title=material.title,
        category=category.slug if category else "-",
        author=material.author,
        description="",
    )

    if material.file_id:
        sent = await callback.bot.send_document(
            chat_id=config.CHANNEL_ID,
            document=material.file_id,
            caption=caption,
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="🤖 Botda ko'rish", url=f"https://t.me/{config.BOT_USERNAME}?start=material_{material.id}")]
            ]),
        )
    elif material.channel_post_url:
        sent = await callback.bot.send_message(
            chat_id=config.CHANNEL_ID,
            text=caption + f"\n\n🔗 {material.channel_post_url}",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="🤖 Botda ko'rish", url=f"https://t.me/{config.BOT_USERNAME}?start=material_{material.id}")]
            ]),
        )
    else:
        await callback.answer("Materialda fayl yoki URL yo'q", show_alert=True)
        return

    async with async_session() as session:
        material = await session.get(BookTranslation, material_id)
        if material:
            material.channel_post_url = f"https://t.me/c/{abs(config.CHANNEL_ID)}/{sent.message_id}"
            await session.commit()

    status_message = await callback.message.edit_text("✅ Material kanalga muvaffaqiyatli nashr qilindi.")
    asyncio.create_task(_auto_delete_message(status_message, delay=6.0))
    await callback.answer()


@router.callback_query(F.data == "admin:add_book")
async def add_book_start(callback: CallbackQuery):
    if not admin_required(callback.from_user.id):
        await callback.answer("Admin emas", show_alert=True)
        return

    markup = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Yangi kitob qo'shish", callback_data="admin:add_book_new")],
        [InlineKeyboardButton(text="✏️ Mavjud kitobni tahrirlash", callback_data="admin:edit_books")],
        [InlineKeyboardButton(text="⬅️ Orqaga", callback_data="admin:back_to_menu")],
    ])
    await callback.message.edit_text(
        "<b>📚 Kitoblar</b>\n\nYangi kitob qo'shing yoki mavjud kitob ma'lumotlarini tahrirlang:",
        reply_markup=markup,
    )
    await callback.answer()


@router.callback_query(F.data == "admin:edit_books")
async def edit_books_list(callback: CallbackQuery):
    if not admin_required(callback.from_user.id):
        await callback.answer("Admin emas", show_alert=True)
        return

    materials = await _get_materials_for_admin()
    builder = InlineKeyboardBuilder()
    for item in materials[:20]:
        label = item.title[:30] + ("..." if len(item.title) > 30 else "")
        builder.button(text=label, callback_data=f"admin:material:{item.id}")
    builder.button(text="⬅️ Orqaga", callback_data="admin:add_book")
    builder.adjust(1)
    await callback.message.edit_text(
        "<b>✏️ Tahrirlash uchun kitobni tanlang:</b>"
        if materials
        else "📭 Hozircha tahrirlanadigan kitob yo'q.",
        reply_markup=builder.as_markup(),
    )
    await callback.answer()


@router.callback_query(F.data == "admin:add_book_new")
async def add_book_new(callback: CallbackQuery, state: FSMContext):
    if not admin_required(callback.from_user.id):
        await callback.answer("Admin emas", show_alert=True)
        return

    state_data = await state.get_data()
    missing_request_id = state_data.get("missing_request_id")
    if isinstance(missing_request_id, int):
        await release_claim(missing_request_id, callback.from_user.id)

    await state.clear()
    categories = await _get_subjects_for_menu()
    builder = InlineKeyboardBuilder()
    for category in categories:
        builder.button(text=category.slug, callback_data=f"admin:book_cat:{category.id}")
    if not categories:
        builder.button(text="❌ Fanlar yo'q", callback_data="admin:no_subjects")
    builder.adjust(1)

    await state.set_state(AdminStates.add_book_category)
    builder.button(text="⬅️ Orqaga", callback_data="admin:add_book")
    await callback.message.edit_text(
        "<b>📚 Kitob qo'shish</b>\n\nAvval fanni tanlang:",
        reply_markup=builder.as_markup(),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("admin:book_cat:"))
async def add_book_select_category(callback: CallbackQuery, state: FSMContext):
    if not admin_required(callback.from_user.id):
        await callback.answer("Admin emas", show_alert=True)
        return

    category_id = int(callback.data.split(":")[-1])
    await state.update_data(category_id=category_id)
    await state.set_state(AdminStates.add_book_language)
    await callback.message.edit_text(
        "<b>📚 Kitob qaysi tilda ekanini tanlang:</b>",
        reply_markup=_build_language_keyboard("admin:book_language"),
    )
    await callback.answer()


@router.callback_query(
    AdminStates.add_book_language,
    F.data.startswith("admin:book_language:"),
)
async def add_book_language(callback: CallbackQuery, state: FSMContext):
    if not admin_required(callback.from_user.id):
        await callback.answer("Admin emas", show_alert=True)
        return

    language = callback.data.rsplit(":", maxsplit=1)[-1]
    if language not in config.SUPPORTED_LANGUAGES:
        await callback.answer("Noma'lum til tanlandi", show_alert=True)
        return

    await state.update_data(language_code=language)
    data = await state.get_data()
    if data.get("missing_request_id"):
        await state.set_state(AdminStates.add_book_author)
        await callback.message.edit_text(
            f"<b>📘 So'rov: {escape(data['title'])}</b>\n\n"
            "Muallifni kiriting (ixtiyoriy):",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="⬅️ Admin menyusi", callback_data="admin:back_to_menu")],
            ]),
        )
        await callback.answer()
        return

    await state.set_state(AdminStates.add_book_title)
    await callback.message.edit_text(
        f"<b>📘 {config.SUPPORTED_LANGUAGES[language]} tilidagi kitob nomini kiriting:</b>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="⬅️ Orqaga", callback_data="admin:back_to_menu")],
        ]),
    )
    await callback.answer()


@router.message(AdminStates.add_book_author)
async def add_book_author(message: Message, state: FSMContext):
    author = (message.text or "").strip()
    await state.update_data(author=author or None)
    await state.set_state(AdminStates.add_book_resource)
    await message.answer(
        "<b>📎 Kitob faylini yuboring</b> yoki Telegram kanal postiga <b>URL</b> yuboring.\n\n"
        "Masalan: PDF, DOC, ZIP yoki https://..."
    )


@router.message(AdminStates.add_book_resource, F.content_type.in_({"document", "text"}))
async def add_book_resource(message: Message, state: FSMContext):
    data = await state.get_data()
    title = data.get("title")
    author = data.get("author")
    language_code = data.get("language_code")
    category_id = data.get("category_id")

    if not title or not language_code or not category_id:
        await message.answer("⛔ Ma'lumotlar to'liq emas. Qayta boshlang.")
        missing_request_id = data.get("missing_request_id")
        if isinstance(missing_request_id, int):
            await release_claim(missing_request_id, message.from_user.id)
        await state.clear()
        return

    file_id = None
    channel_url = None
    if message.document:
        file_id = message.document.file_id
    elif message.text and message.text.startswith("http"):
        channel_url = message.text.strip()
    else:
        await message.answer("⚠️ Faqat fayl yoki URL qabul qilinadi.")
        return

    missing_request_id = data.get("missing_request_id")
    category_missing = False
    request_claim_valid = True
    async with async_session() as session:
        category = await session.get(Category, category_id)
        if category is None:
            category_missing = True
            await session.rollback()
        elif isinstance(missing_request_id, int):
            result = await session.execute(
                update(MissingResourceRequest)
                .where(
                    MissingResourceRequest.id == missing_request_id,
                    MissingResourceRequest.status == MissingResourceStatus.PENDING,
                    MissingResourceRequest.claimed_by == message.from_user.id,
                )
                .values(
                    status=MissingResourceStatus.ADDED,
                    claimed_by=None,
                    claimed_at=None,
                )
            )
            if result.rowcount != 1:
                await session.rollback()
                request_claim_valid = False

        if not category_missing and request_claim_valid:
            book = Book(category_id=category.id, original_language=language_code)
            session.add(book)
            await session.flush()

            translation = BookTranslation(
                book_id=book.id,
                language_code=language_code,
                title=title,
                author=author,
                file_id=file_id,
                channel_post_url=channel_url,
            )
            session.add(translation)
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                request_claim_valid = False

    if category_missing:
        if isinstance(missing_request_id, int):
            await release_claim(missing_request_id, message.from_user.id)
        await message.answer("⚠️ Fan topilmadi. Qayta urinib ko'ring.")
        await state.clear()
        return

    if not request_claim_valid:
        if isinstance(missing_request_id, int):
            await release_claim(missing_request_id, message.from_user.id)
        await message.answer(
            "⛔ So'rov qayta ishlanmadi: u boshqa admin tomonidan hal qilingan "
            "yoki bu til uchun kitob oldin qo'shilgan."
        )
        await state.clear()
        return

    caption = build_material_caption(title=title, category=category.slug, author=author, description="")
    success_message = await message.answer(f"✅ Kitob muvaffaqiyatli qo'shildi.\n\n{caption}")
    notification_chat_id = data.get("notification_chat_id")
    notification_message_id = data.get("notification_message_id")
    if (
        isinstance(missing_request_id, int)
        and isinstance(notification_chat_id, int)
        and isinstance(notification_message_id, int)
    ):
        try:
            await message.bot.edit_message_text(
                chat_id=notification_chat_id,
                message_id=notification_message_id,
                text=f"✅ <b>So'rov #{missing_request_id} bazaga qo'shildi.</b>",
            )
        except TelegramAPIError:
            logger.exception(
                "Could not update admin notification for request %s",
                missing_request_id,
            )
    asyncio.create_task(_auto_delete_message(success_message, delay=6.0))
    await state.clear()


@router.callback_query(F.data == "admin:broadcast")
async def broadcast_start(callback: CallbackQuery, state: FSMContext):
    if not admin_required(callback.from_user.id):
        await callback.answer("Admin emas", show_alert=True)
        return

    await state.set_state(AdminStates.broadcast)
    await callback.message.edit_text(
        "<b>📣 Broadcast xabarini yuboring.</b>\n\nBarcha foydalanuvchilarga jo'natiladi."
    )
    await callback.answer()


@router.message(AdminStates.broadcast)
async def broadcast_send(message: Message, state: FSMContext):
    if not admin_required(message.from_user.id):
        await state.clear()
        await message.answer("⛔ Siz admin emassiz.")
        return

    text = (message.text or "").strip()
    if not text:
        await message.answer("Xabar matni bo'sh bo'lmasligi kerak.")
        return

    async with async_session() as session:
        users = (
            await session.execute(
                select(User).where(User.telegram_id.not_in(config.ADMIN_IDS))
            )
        ).scalars().all()

    recipient_ids = [user.telegram_id for user in users]
    sent, failures = await send_broadcast(message.bot, recipient_ids, text)

    await state.clear()
    failed = sum(failures.values())
    result_lines = [
        "<b>📣 Broadcast yakunlandi.</b>",
        f"Yuborildi: <b>{sent}/{len(recipient_ids)}</b>",
        f"Yetkazilmadi: <b>{failed}</b>",
    ]
    failure_labels = {
        "blocked_or_not_started": "Botni bloklagan yoki hali /start bosmagan",
        "rate_limited": "Telegram vaqtincha cheklagan",
        "network_error": "Tarmoq xatosi (qayta urinishlardan so'ng ham)",
        "rejected": "Telegram xabarni rad etgan",
        "telegram_error": "Telegram API xatosi",
    }
    result_lines.extend(
        f"• {failure_labels[reason]}: <b>{count}</b>"
        for reason, count in failures.items()
    )
    broadcast_message = await message.answer("\n".join(result_lines))
    asyncio.create_task(_auto_delete_message(broadcast_message, delay=6.0))


@router.callback_query(F.data == "admin:stats")
async def admin_stats(callback: CallbackQuery):
    if not admin_required(callback.from_user.id):
        await callback.answer("Admin emas", show_alert=True)
        return

    async with async_session() as session:
        total_users = await session.scalar(select(func.count()).select_from(User))
        all_books = await session.scalar(select(func.count()).select_from(Book))

    text = (
        "<b>📊 Statistika</b>\n\n"
        f"Foydalanuvchilar soni: <b>{total_users or 0}</b>\n"
        f"Kitoblar soni: <b>{all_books or 0}</b>\n"
    )

    await callback.message.edit_text(text)
    await callback.answer()
