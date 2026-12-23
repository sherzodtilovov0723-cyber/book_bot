from __future__ import annotations

import logging
import re
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database.models import (
    Book,
    BookTranslation,
    Category,
    CategoryTranslation,
    CategoryType,
    CategorizedContent,
    Channel,
    Direction,
    Program,
    RawContent,
    Subject,
)
logger = logging.getLogger(__name__)
MECHANICS_SLUG = "mechanics"
SUPPORTED_CATALOG_LANGUAGES = ("uz_latn", "ru", "en")


@dataclass(frozen=True)
class MechanicsSection:
    title: str
    slug: str
    translations: dict[str, str]


SECTIONS: tuple[MechanicsSection, ...] = (
    MechanicsSection(
        "Theoretical Mechanics",
        "theoretical_mechanics",
        {
            "uz_latn": "Nazariy mexanika",
            "ru": "Теоретическая механика",
            "en": "Theoretical Mechanics",
        },
    ),
    MechanicsSection(
        "Fluid & Gas Mechanics",
        "fluid_gas_mechanics",
        {
            "uz_latn": "Suyuqlik va gaz mexanikasi",
            "ru": "Механика жидкости и газа",
            "en": "Fluid & Gas Mechanics",
        },
    ),
    MechanicsSection(
        "Solid Mechanics & Elasticity",
        "solid_mechanics_elasticity",
        {
            "uz_latn": "Qattiq jismlar va elastiklik mexanikasi",
            "ru": "Механика твёрдого тела и теория упругости",
            "en": "Solid Mechanics & Elasticity",
        },
    ),
    MechanicsSection(
        "Strength of Materials",
        "strength_of_materials",
        {
            "uz_latn": "Materiallar qarshiligi",
            "ru": "Сопротивление материалов",
            "en": "Strength of Materials",
        },
    ),
    MechanicsSection(
        "Applied & Engineering Mechanics",
        "applied_engineering_mechanics",
        {
            "uz_latn": "Amaliy va muhandislik mexanikasi",
            "ru": "Прикладная и инженерная механика",
            "en": "Applied & Engineering Mechanics",
        },
    ),
    MechanicsSection(
        "Quantum & Relativistic Mechanics",
        "quantum_relativistic_mechanics",
        {
            "uz_latn": "Kvant va relyativistik mexanika",
            "ru": "Квантовая и релятивистская механика",
            "en": "Quantum & Relativistic Mechanics",
        },
    ),
)

ROOT_TRANSLATIONS = {
    "uz_latn": "Mexanika",
    "ru": "Механика",
    "en": "Mechanics",
}
SECTION_BY_TITLE = {item.title.casefold(): item for item in SECTIONS}


def slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", value.casefold()).strip("_")
    return slug or "section"


async def _save_translations(
    session: AsyncSession,
    category: Category,
    translations: dict[str, str],
) -> None:
    existing = {
        item.language_code: item
        for item in (
            await session.execute(
                select(CategoryTranslation).where(
                    CategoryTranslation.category_id == category.id
                )
            )
        ).scalars()
    }
    for language in existing.keys() - translations.keys():
        await session.delete(existing[language])
    for language, name in translations.items():
        translation = existing.get(language)
        if translation is None:
            session.add(
                CategoryTranslation(
                    category_id=category.id,
                    language_code=language,
                    name=name,
                )
            )
        elif translation.name != name:
            translation.name = name


async def seed_mechanics_catalog(session: AsyncSession) -> dict[str, int]:
    """Create the single Mechanics root and its localized section taxonomy."""
    direction = await session.scalar(
        select(Direction).where(Direction.title == ROOT_TRANSLATIONS["uz_latn"])
    )
    if direction is None:
        direction = Direction(title=ROOT_TRANSLATIONS["uz_latn"])
        session.add(direction)
        await session.flush()

    root = await session.scalar(
        select(Category).where(Category.slug == MECHANICS_SLUG)
    )
    if root is None:
        root = Category(
            slug=MECHANICS_SLUG,
            category_type=CategoryType.DIRECTION,
            parent_id=None,
        )
        session.add(root)
        await session.flush()
    await _save_translations(session, root, ROOT_TRANSLATIONS)

    section_ids: dict[str, int] = {}
    for section_data in SECTIONS:
        subject = await session.scalar(
            select(Subject).where(
                Subject.direction_id == direction.id,
                Subject.title == section_data.title,
            )
        )
        if subject is None:
            subject = Subject(
                direction_id=direction.id,
                title=section_data.title,
            )
            session.add(subject)
            await session.flush()

        category = await session.scalar(
            select(Category).where(Category.slug == section_data.slug)
        )
        if category is None:
            category = Category(
                slug=section_data.slug,
                category_type=CategoryType.SUBJECT,
                parent_id=root.id,
            )
            session.add(category)
            await session.flush()
        await _save_translations(session, category, section_data.translations)
        section_ids[section_data.title] = category.id

    await session.flush()
    await session.execute(
        Program.__table__.update().values(subject_id=None)
    )
    await session.execute(
        CategorizedContent.__table__.update().values(program_id=None)
    )
    return section_ids


def build_channel_post_url(channel: Channel, message_id: int) -> str | None:
    if channel.username:
        return f"https://t.me/{channel.username}/{message_id}"
    chat_id = str(channel.telegram_chat_id)
    if chat_id.startswith("-100"):
        return f"https://t.me/c/{chat_id[4:]}/{message_id}"
    return None


async def sync_raw_content_catalog(
    session: AsyncSession,
    raw: RawContent,
    channel: Channel,
) -> bool:
    """Link a confidently classified channel item to the mechanics book catalog."""
    section = SECTION_BY_TITLE.get((raw.subject_category or "").casefold())
    if section is None:
        return False

    section_category = await session.scalar(
        select(Category).where(Category.slug == section.slug)
    )
    mechanics = await session.scalar(
        select(Direction).where(Direction.title == ROOT_TRANSLATIONS["uz_latn"])
    )
    subject = None
    if mechanics is not None:
        subject = await session.scalar(
            select(Subject).where(
                Subject.direction_id == mechanics.id,
                Subject.title == section.title,
            )
        )
    if section_category is None or mechanics is None or subject is None:
        logger.error(
            "Mechanics taxonomy is incomplete; cannot link channel content: raw_id=%s",
            raw.id,
        )
        return False

    categorized = await session.scalar(
        select(CategorizedContent).where(
            CategorizedContent.raw_content_id == raw.id
        )
    )
    if categorized is None:
        categorized = CategorizedContent(raw_content_id=raw.id)
        session.add(categorized)
    categorized.direction_id = mechanics.id
    categorized.subject_id = subject.id
    categorized.program_id = None
    categorized.language_code = raw.language_code
    raw.status = "categorized"

    translation = await session.scalar(
        select(BookTranslation).where(
            BookTranslation.source_raw_content_id == raw.id
        )
    )
    if raw.language_code not in SUPPORTED_CATALOG_LANGUAGES:
        if translation is not None:
            book = await session.get(Book, translation.book_id)
            await session.delete(translation)
            await session.flush()
            has_translations = await session.scalar(
                select(BookTranslation.id)
                .where(BookTranslation.book_id == translation.book_id)
                .limit(1)
            )
            if book is not None and has_translations is None:
                await session.delete(book)
        return True

    has_catalog_resource = raw.media_type == "document" or bool(raw.links)
    if not has_catalog_resource:
        return True

    title = (raw.title or "").strip()
    if not title:
        title = f"Telegram post {raw.message_id}"
    if translation is None:
        book = Book(
            category_id=section_category.id,
            original_language=raw.language_code,
        )
        session.add(book)
        await session.flush()
        translation = BookTranslation(
            book_id=book.id,
            language_code=raw.language_code,
            title=title[:500],
            channel_message_id=raw.message_id,
            channel_post_url=build_channel_post_url(channel, raw.message_id),
            source_raw_content_id=raw.id,
        )
        session.add(translation)
    else:
        book = await session.get(Book, translation.book_id)
        if book is None:
            logger.error(
                "Source-linked book translation has no book: raw_id=%s",
                raw.id,
            )
            return False
        book.category_id = section_category.id
        book.original_language = raw.language_code
        translation.language_code = raw.language_code
        translation.title = title[:500]
        translation.channel_message_id = raw.message_id
        translation.channel_post_url = build_channel_post_url(channel, raw.message_id)
    return True
