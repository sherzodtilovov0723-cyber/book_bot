from __future__ import annotations

import argparse
import asyncio
import json
import logging
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from config import BASE_DIR
from database.engine import async_session, engine, init_db
from database.models import (
    Book,
    BookCategoryAssignment,
    BookTranslation,
    Category,
    CategoryTranslation,
    CategoryType,
    LibraryBookMetadata,
)
from scripts.seed_literature import load_records

logger = logging.getLogger(__name__)
DEFAULT_INPUT = BASE_DIR / "JSONLAR" / "library.json"
ROOT_SLUG = "mechanics"
ROOT_TRANSLATIONS = {
    "uz_latn": "Mexanika",
    "ru": "Механика",
    "en": "Mechanics",
}
DOMAIN_CATEGORY_SLUGS = {
    "nazariy_mexanika": "theoretical_mechanics",
    "osmon_mexanikasi": "library_celestial_mechanics",
    "matematik_usullar": "library_mathematical_methods",
    "suyuqlik_gaz": "fluid_gas_mechanics",
    "elastiklik": "solid_mechanics_elasticity",
    "TMM_tutash_muhit": "solid_mechanics_elasticity",
    "materiallar_qarshiligi": "strength_of_materials",
    "qurilish_mexanikasi": "applied_engineering_mechanics",
    "FEM_CAE": "applied_engineering_mechanics",
    "boshqa": "library_other",
    "talim": "library_education",
    "tebranishlar": "library_vibrations",
}
CATEGORY_TRANSLATIONS = {
    "theoretical_mechanics": {
        "uz_latn": "Nazariy mexanika",
        "ru": "Теоретическая механика",
        "en": "Theoretical Mechanics",
    },
    "library_celestial_mechanics": {
        "uz_latn": "Osmon mexanikasi",
        "ru": "Небесная механика",
        "en": "Celestial mechanics",
    },
    "library_mathematical_methods": {
        "uz_latn": "Matematik usullar",
        "ru": "Математические методы",
        "en": "Mathematical methods",
    },
    "fluid_gas_mechanics": {
        "uz_latn": "Suyuqlik va gaz mexanikasi",
        "ru": "Механика жидкости и газа",
        "en": "Fluid & Gas Mechanics",
    },
    "solid_mechanics_elasticity": {
        "uz_latn": "Qattiq jismlar va elastiklik mexanikasi",
        "ru": "Механика твёрдого тела и теория упругости",
        "en": "Solid Mechanics & Elasticity",
    },
    "strength_of_materials": {
        "uz_latn": "Materiallar qarshiligi",
        "ru": "Сопротивление материалов",
        "en": "Strength of Materials",
    },
    "applied_engineering_mechanics": {
        "uz_latn": "Amaliy va muhandislik mexanikasi",
        "ru": "Прикладная и инженерная механика",
        "en": "Applied & Engineering Mechanics",
    },
    "library_other": {
        "uz_latn": "Boshqa",
        "ru": "Другое",
        "en": "Other",
    },
    "library_education": {
        "uz_latn": "Ta'lim",
        "ru": "Образование",
        "en": "Education",
    },
    "library_vibrations": {
        "uz_latn": "Tebranishlar",
        "ru": "Колебания",
        "en": "Vibrations",
    },
}
APP_LANGUAGE_CODES = {
    "uz": "uz_latn",
    "eng": "en",
    "ru": "ru",
    "other": "other",
}


async def _ensure_categories(session: AsyncSession) -> dict[str, int]:
    root = await session.scalar(select(Category).where(Category.slug == ROOT_SLUG))
    if root is None:
        root = Category(slug=ROOT_SLUG, category_type=CategoryType.DIRECTION)
        session.add(root)
        await session.flush()

    root_translations = ROOT_TRANSLATIONS.items()
    for language, name in root_translations:
        translation = await session.scalar(
            select(CategoryTranslation).where(
                CategoryTranslation.category_id == root.id,
                CategoryTranslation.language_code == language,
            )
        )
        if translation is None:
            session.add(
                CategoryTranslation(
                    category_id=root.id,
                    language_code=language,
                    name=name,
                )
            )

    slugs = dict.fromkeys(DOMAIN_CATEGORY_SLUGS.values())
    category_ids: dict[str, int] = {}
    for slug in slugs:
        category = await session.scalar(
            select(Category).where(Category.slug == slug)
        )
        if category is None:
            category = Category(
                slug=slug,
                category_type=CategoryType.SUBJECT,
                parent_id=root.id,
            )
            session.add(category)
            await session.flush()
        for language, name in CATEGORY_TRANSLATIONS[slug].items():
            translation = await session.scalar(
                select(CategoryTranslation).where(
                    CategoryTranslation.category_id == category.id,
                    CategoryTranslation.language_code == language,
                )
            )
            if translation is None:
                session.add(
                    CategoryTranslation(
                        category_id=category.id,
                        language_code=language,
                        name=name,
                    )
                )
        category_ids[slug] = category.id

    await session.flush()
    return category_ids


def _display_author(authors: Sequence[str]) -> str | None:
    if not authors:
        return None
    return "; ".join(authors)[:255]


def _search_text(record: Mapping[str, Any]) -> str:
    values = [
        record["title"],
        *record["authors"],
        *record["domain"],
        record["kind"] or "",
        record["level"] or "",
        *record["topics"],
        *(
            keyword
            for keywords in record["keywords"].values()
            for keyword in keywords
        ),
        record["description_uz"] or "",
    ]
    return " ".join(value.strip() for value in values if value.strip()).casefold()


async def seed_library_records(
    records: Sequence[Mapping[str, Any]],
    session_factory: async_sessionmaker[AsyncSession],
) -> dict[str, int]:
    """Upsert library records into the existing book/category schema."""
    if not records:
        raise ValueError("No library records were provided")

    msg_ids = [record["msg_id"] for record in records]
    if len(set(msg_ids)) != len(msg_ids):
        raise ValueError("Library records contain duplicate msg_id values")

    domain_counts: Counter[str] = Counter()
    async with session_factory() as session:
        async with session.begin():
            category_ids = await _ensure_categories(session)
            for record in records:
                domains = list(record["domain"]) or ["boshqa"]
                domain_counts.update(record["domain"])
                category_ids_for_record = list(
                    dict.fromkeys(
                        category_ids[DOMAIN_CATEGORY_SLUGS.get(domain, "library_other")]
                        for domain in domains
                    )
                )
                primary_category_id = category_ids_for_record[0]
                metadata = await session.scalar(
                    select(LibraryBookMetadata).where(
                        LibraryBookMetadata.msg_id == record["msg_id"]
                    )
                )

                if metadata is None:
                    book = Book(
                        category_id=primary_category_id,
                        original_language=record["language"],
                    )
                    session.add(book)
                    await session.flush()
                    translation = BookTranslation(
                        book_id=book.id,
                        language_code=APP_LANGUAGE_CODES[record["language"]],
                    )
                    metadata = LibraryBookMetadata(
                        book_id=book.id,
                        msg_id=record["msg_id"],
                        link=record["link"],
                        language=record["language"],
                    )
                    session.add_all((translation, metadata))
                else:
                    book = await session.get(Book, metadata.book_id)
                    if book is None:
                        raise RuntimeError(
                            f"Library metadata references missing book "
                            f"for msg_id={record['msg_id']}"
                        )
                    translation = await session.scalar(
                        select(BookTranslation).where(
                            BookTranslation.book_id == book.id
                        )
                    )
                    if translation is None:
                        translation = BookTranslation(
                            book_id=book.id,
                            language_code=APP_LANGUAGE_CODES[record["language"]],
                        )
                        session.add(translation)

                book.category_id = primary_category_id
                book.original_language = record["language"]
                translation.language_code = APP_LANGUAGE_CODES[record["language"]]
                translation.title = record["title"][:500]
                translation.author = _display_author(record["authors"])
                translation.channel_message_id = record["msg_id"]
                translation.channel_post_url = record["link"][:500]

                metadata.link = record["link"]
                metadata.authors = list(record["authors"])
                metadata.year = record["year"]
                metadata.language = record["language"]
                metadata.pages = record["pages"]
                metadata.domain = list(record["domain"])
                metadata.kind = record["kind"]
                metadata.level = record["level"]
                metadata.is_book = record["is_book"]
                metadata.topics = list(record["topics"])
                metadata.keywords = dict(record["keywords"])
                metadata.description_uz = record["description_uz"]
                metadata.rating = record["rating"]
                metadata.confidence = record["confidence"]
                metadata.search_text = _search_text(record)

                await session.execute(
                    delete(BookCategoryAssignment).where(
                        BookCategoryAssignment.book_id == book.id
                    )
                )
                assignments = [
                    BookCategoryAssignment(
                        book_id=book.id,
                        category_id=category_ids[
                            DOMAIN_CATEGORY_SLUGS.get(domain, "library_other")
                        ],
                        source_domain=domain,
                    )
                    for domain in record["domain"]
                ]
                if assignments:
                    session.add_all(assignments)

            await session.flush()
            saved_count = await session.scalar(
                select(func.count())
                .select_from(LibraryBookMetadata)
                .where(LibraryBookMetadata.msg_id.in_(msg_ids))
            )
            if saved_count != len(records):
                raise RuntimeError(
                    f"Library seed verification failed: expected {len(records)}, "
                    f"found {saved_count}"
                )

    return dict(sorted(domain_counts.items()))


async def _run(input_path: Path) -> tuple[int, dict[str, int]]:
    if engine.url.get_backend_name() != "sqlite":
        raise RuntimeError(
            "This importer targets the SQLite database configured by DATABASE_URL"
        )

    records = await asyncio.to_thread(load_records, input_path)
    await init_db()
    groups = await seed_library_records(records, async_session)
    return len(records), groups


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Import JSON library records into the bot's SQLite book catalog."
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=DEFAULT_INPUT,
        help="JSON array path (default: JSONLAR/library.json)",
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        count, groups = asyncio.run(_run(args.input))
    except (OSError, json.JSONDecodeError, ValueError, RuntimeError):
        logger.exception("SQLite library import failed; transaction rolled back")
        raise SystemExit(1) from None
    print(
        f"Seeded and verified {count}/{count} records in the SQLite book catalog."
    )
    print(f"Domain groups: {json.dumps(groups, ensure_ascii=False, sort_keys=True)}")


if __name__ == "__main__":
    main()
