import asyncio

from sqlalchemy import func, inspect, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import services.classification.pipeline as pipeline
from database.engine import _migrate_catalog_columns
from database.models import (
    Base,
    Book,
    BookTranslation,
    Category,
    CategoryTranslation,
    CategorizedContent,
    Channel,
    Direction,
    Program,
    RawContent,
    Subject,
)
from services.mechanics_catalog import (
    SECTIONS,
    seed_mechanics_catalog,
    sync_raw_content_catalog,
)


def test_mechanics_catalog_seeding_is_localized_and_idempotent():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        factory = async_sessionmaker(
            engine,
            class_=AsyncSession,
            expire_on_commit=False,
        )

        async with factory() as session:
            await seed_mechanics_catalog(session)
            await seed_mechanics_catalog(session)
            await session.commit()

            assert await session.scalar(
                select(func.count()).select_from(Direction)
            ) == 1
            assert await session.scalar(
                select(func.count()).select_from(Subject)
            ) == len(SECTIONS)
            assert await session.scalar(
                select(func.count()).select_from(Program)
            ) == 0
            assert await session.scalar(
                select(func.count()).select_from(Category)
            ) == len(SECTIONS) + 1
            assert await session.scalar(
                select(func.count()).select_from(CategoryTranslation)
            ) == (len(SECTIONS) + 1) * 3

        await engine.dispose()

    asyncio.run(run())


def test_classified_channel_resource_is_linked_to_book_catalog_once():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        factory = async_sessionmaker(
            engine,
            class_=AsyncSession,
            expire_on_commit=False,
        )

        async with factory() as session:
            await seed_mechanics_catalog(session)
            channel = Channel(
                telegram_chat_id=-100123456,
                title="Mechanics",
                username="mechanics",
            )
            session.add(channel)
            await session.flush()
            raw = RawContent(
                channel_id=channel.id,
                message_id=42,
                title="Fluid mechanics",
                text="Fluid mechanics textbook",
                media_type="document",
                media_metadata={"file_name": "fluid.pdf"},
                links=["https://example.com/fluid"],
                language_code="en",
                subject_category="Fluid & Gas Mechanics",
                is_classified=True,
            )
            session.add(raw)
            await session.flush()

            assert await sync_raw_content_catalog(session, raw, channel)
            await session.commit()
            assert await sync_raw_content_catalog(session, raw, channel)
            await session.commit()

            translation = await session.scalar(select(BookTranslation))
            book = await session.scalar(select(Book))
            categorized = await session.scalar(select(CategorizedContent))
            assert translation is not None
            assert translation.title == "Fluid mechanics"
            assert translation.language_code == "en"
            assert translation.channel_post_url == "https://t.me/mechanics/42"
            assert translation.source_raw_content_id == raw.id
            assert book is not None
            category = await session.get(Category, book.category_id)
            assert category is not None
            assert category.slug == "fluid_gas_mechanics"
            assert categorized is not None
            assert categorized.language_code == "en"
            assert categorized.program_id is None
            assert await session.scalar(
                select(func.count()).select_from(BookTranslation)
            ) == 1

        await engine.dispose()

    asyncio.run(run())


def test_unknown_language_is_classified_without_creating_catalog_translation():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        factory = async_sessionmaker(
            engine,
            class_=AsyncSession,
            expire_on_commit=False,
        )

        async with factory() as session:
            await seed_mechanics_catalog(session)
            channel = Channel(telegram_chat_id=-100123457, title="Mechanics")
            session.add(channel)
            await session.flush()
            raw = RawContent(
                channel_id=channel.id,
                message_id=43,
                title="Fluid mechanics",
                media_type="document",
                language_code="unknown",
                subject_category="Fluid & Gas Mechanics",
                is_classified=True,
            )
            session.add(raw)
            await session.flush()

            assert await sync_raw_content_catalog(session, raw, channel)
            await session.commit()
            assert await session.scalar(select(BookTranslation)) is None
            assert raw.status == "categorized"

        await engine.dispose()

    asyncio.run(run())


def test_retry_classification_uses_persisted_document_text(monkeypatch):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        factory = async_sessionmaker(
            engine,
            class_=AsyncSession,
            expire_on_commit=False,
        )
        monkeypatch.setattr(pipeline, "async_session", factory)

        async with factory() as session:
            await seed_mechanics_catalog(session)
            channel = Channel(telegram_chat_id=-100123458, title="Mechanics")
            session.add(channel)
            await session.flush()
            raw = RawContent(
                channel_id=channel.id,
                message_id=44,
                title="sopromat.pdf",
                text="Учебник",
                extracted_text="Сопротивление материалов",
                media_type="document",
                media_metadata={"file_name": "sopromat.pdf"},
                language_code="unknown",
                subject_category="Uncategorized",
                is_classified=True,
            )
            session.add(raw)
            await session.commit()

        assert await pipeline.classify_pending_resources(
            reclassify_uncategorized=True
        ) == 1

        async with factory() as session:
            raw = await session.scalar(select(RawContent))
            assert raw.subject_category == "Strength of Materials"
            assert raw.language_code == "ru"
            assert raw.status == "categorized"
            categorized = await session.scalar(select(CategorizedContent))
            assert categorized is not None
            assert categorized.program_id is None
            translation = await session.scalar(select(BookTranslation))
            assert translation is not None
            assert translation.title == "sopromat.pdf"

        await engine.dispose()

    asyncio.run(run())


def test_legacy_categorized_content_program_column_becomes_nullable():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

            def make_legacy_table(sync_connection):
                sync_connection.exec_driver_sql("DROP TABLE categorized_contents")
                sync_connection.exec_driver_sql(
                    "CREATE TABLE categorized_contents ("
                    "id INTEGER NOT NULL PRIMARY KEY, "
                    "raw_content_id INTEGER NOT NULL, "
                    "direction_id INTEGER NOT NULL, "
                    "subject_id INTEGER NOT NULL, "
                    "program_id INTEGER NOT NULL, "
                    "language_code VARCHAR(10) NOT NULL DEFAULT 'uz_latn', "
                    "categorized_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP)"
                )
                _migrate_catalog_columns(sync_connection)

            await connection.run_sync(make_legacy_table)
            columns = await connection.run_sync(
                lambda sync_connection: {
                    column["name"]: column
                    for column in inspect(sync_connection).get_columns(
                        "categorized_contents"
                    )
                }
            )
            assert columns["program_id"]["nullable"] is True
            raw_columns = await connection.run_sync(
                lambda sync_connection: {
                    column["name"]
                    for column in inspect(sync_connection).get_columns("raw_contents")
                }
            )
            assert "extracted_text" in raw_columns
        await engine.dispose()

    asyncio.run(run())
