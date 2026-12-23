import asyncio

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import database.requests as db
from database.models import (
    Base,
    Book,
    BookCategoryAssignment,
    BookTranslation,
    Category,
    LibraryBookMetadata,
)
from scripts.seed_library_sqlite import seed_library_records
from scripts.seed_literature import normalize_record


def test_sqlite_library_seed_preserves_metadata_and_all_domain_groups(monkeypatch):
    records = [
        normalize_record(
            {
                "msg_id": 1042,
                "link": "https://example.test/1042",
                "title": "Osmon mexanikasi",
                "authors": ["A. Muallif", "B. Muallif"],
                "year": 2020,
                "language": "ru",
                "pages": 120,
                "domain": ["nazariy_mexanika", "osmon_mexanikasi"],
                "kind": "nazariy",
                "level": "magistr",
                "is_book": False,
                "topics": ["astrodinamika"],
                "keywords": {"uz": ["orbita"], "en": ["orbit"]},
                "description_uz": "Orbitalar haqida",
                "rating": 4,
                "confidence": 0.9,
            },
            0,
        )
    ]

    async def run():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        factory = async_sessionmaker(
            engine,
            class_=AsyncSession,
            expire_on_commit=False,
        )
        monkeypatch.setattr(db, "async_session", factory)

        groups = await seed_library_records(records, factory)
        await seed_library_records(records, factory)

        async with factory() as session:
            assert await session.scalar(select(func.count()).select_from(Book)) == 1
            assert await session.scalar(
                select(func.count()).select_from(BookTranslation)
            ) == 1
            metadata = await session.scalar(select(LibraryBookMetadata))
            assert metadata is not None
            assert metadata.msg_id == 1042
            assert metadata.authors == ["A. Muallif", "B. Muallif"]
            assert metadata.domain == ["nazariy_mexanika", "osmon_mexanikasi"]
            assert metadata.is_book is False
            assert metadata.keywords["eng"] == ["orbit"]
            assert await session.scalar(
                select(func.count()).select_from(BookCategoryAssignment)
            ) == 2
            celestial = await session.scalar(
                select(Category).where(
                    Category.slug == "library_celestial_mechanics"
                )
            )
            assert celestial is not None
            grouped_books = await db.get_books_by_category_and_language(
                celestial.id,
                "ru",
            )
            assert len(grouped_books) == 1

        search_results = await db.search_catalog("astrodinamika", "ru")
        assert len(search_results[1]) == 1
        assert search_results[1][0].title == "Osmon mexanikasi"
        assert groups == {
            "nazariy_mexanika": 1,
            "osmon_mexanikasi": 1,
        }
        await engine.dispose()

    asyncio.run(run())
