import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace

from sqlalchemy import inspect, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import services.channel_catalog as channel_catalog
from database.engine import _migrate_catalog_columns
from database.models import Base, Channel, RawContent
from services.channel_catalog import IndexedMessage, extract_bot_message


def test_bot_update_extracts_media_ids_and_links():
    photo = SimpleNamespace(
        file_id="bot-file-id",
        file_unique_id="unique-id",
        file_size=1234,
        width=640,
        height=480,
    )
    message = SimpleNamespace(
        chat=SimpleNamespace(id=-100123, title="Test channel", username="test_channel"),
        message_id=7,
        date=datetime.now(timezone.utc),
        text=None,
        caption="Read https://example.com.",
        photo=[photo],
        video=None,
        document=None,
        audio=None,
        animation=None,
        voice=None,
        video_note=None,
        entities=[],
        caption_entities=[],
        media_group_id=None,
    )

    result = extract_bot_message(message)

    assert result.message_id == 7
    assert result.media_type == "photo"
    assert result.file_id == "bot-file-id"
    assert result.file_unique_id == "unique-id"
    assert result.title == "Read https://example.com."
    assert result.links == ["https://example.com"]
    assert result.link_contexts == [{"url": "https://example.com", "context": "Read"}]
    assert result.media_metadata["file_size"] == 1234
    assert result.has_protected_content is False


def test_bot_update_extracts_document_name_size_id_and_caption_context():
    document = SimpleNamespace(
        file_id="document-file-id",
        file_unique_id="document-unique-id",
        file_name="guide.pdf",
        file_size=4096,
        mime_type="application/pdf",
    )
    message = SimpleNamespace(
        chat=SimpleNamespace(id=-100123, title="Test channel", username="test_channel"),
        message_id=8,
        date=datetime.now(timezone.utc),
        text=None,
        caption="Download guide: https://example.com/guide",
        photo=None,
        video=None,
        document=document,
        audio=None,
        animation=None,
        voice=None,
        video_note=None,
        entities=[],
        caption_entities=[],
        media_group_id=None,
    )

    result = extract_bot_message(message)

    assert result.media_type == "document"
    assert result.file_id == "document-file-id"
    assert result.media_metadata["file_name"] == "guide.pdf"
    assert result.media_metadata["file_size"] == 4096
    assert result.links == ["https://example.com/guide"]
    assert result.link_contexts == [
        {"url": "https://example.com/guide", "context": "Download guide"}
    ]


def test_ingestion_is_idempotent_and_preserves_categorization(monkeypatch):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        factory = async_sessionmaker(
            engine,
            class_=AsyncSession,
            expire_on_commit=False,
        )
        monkeypatch.setattr(channel_catalog, "async_session", factory)
        timestamp = datetime.now(timezone.utc)

        first = IndexedMessage(
            telegram_chat_id=-100123,
            channel_title="Test channel",
            channel_username="test_channel",
            message_id=5,
            message_date=timestamp,
            text="Original caption",
            media_type="document",
            file_id="bot-file-id",
            file_unique_id="unique-id",
            links=["https://example.com"],
            link_contexts=[
                {"url": "https://example.com", "context": "Open the guide"}
            ],
            media_metadata={"file_size": 99},
        )
        await channel_catalog.store_indexed_message(first)
        async with factory() as session:
            raw = (await session.execute(select(RawContent))).scalar_one()
            assert raw.title == "Original caption"
            assert raw.description == "Original caption"
            assert raw.link_contexts == [
                {"url": "https://example.com", "context": "Open the guide"}
            ]
            assert raw.status == "uncategorized"
            assert raw.is_classified is True
            assert raw.language_code == "unknown"
            assert raw.subject_category == "Uncategorized"
            raw.status = "categorized"
            await session.commit()

        await channel_catalog.store_indexed_message(
            IndexedMessage(
                telegram_chat_id=-100123,
                channel_title="Test channel",
                channel_username="test_channel",
                message_id=5,
                message_date=timestamp,
                text="Updated caption",
                media_type="document",
                file_id="bot-file-id",
                file_unique_id="unique-id",
                link_contexts=[
                    {"url": "https://example.com", "context": "Updated context"}
                ],
            ),
        )

        async with factory() as session:
            contents = (await session.execute(select(RawContent))).scalars().all()
            channel = (await session.execute(select(Channel))).scalar_one()
            assert len(contents) == 1
            assert contents[0].text == "Updated caption"
            assert contents[0].status == "categorized"
            assert contents[0].is_classified is True
            assert contents[0].file_id == "bot-file-id"
            assert contents[0].file_unique_id == "unique-id"
            assert contents[0].link_contexts == [
                {"url": "https://example.com", "context": "Updated context"}
            ]
            assert channel.last_message_id == 5

        await engine.dispose()

    asyncio.run(run())


def test_ingestion_classifies_from_extracted_document_text(monkeypatch):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        factory = async_sessionmaker(
            engine,
            class_=AsyncSession,
            expire_on_commit=False,
        )
        monkeypatch.setattr(channel_catalog, "async_session", factory)

        await channel_catalog.store_indexed_message(
            IndexedMessage(
                telegram_chat_id=-100123,
                channel_title="Test channel",
                channel_username="test_channel",
                message_id=15,
                message_date=datetime.now(timezone.utc),
                text="Attached document",
                media_type="document",
                file_id="document-file-id",
                file_unique_id="document-unique-id",
                media_metadata={
                    "file_name": "sopromat.pdf",
                    "mime_type": "application/pdf",
                },
                extracted_text="Сопротивление материалов. Учебник.",
                document_text_status="extracted",
            )
        )

        async with factory() as session:
            raw = (await session.execute(select(RawContent))).scalar_one()
            assert raw.text == "Attached document"
            assert raw.language_code == "ru"
            assert raw.subject_category == "Strength of Materials"
            assert raw.is_classified is True
            assert raw.media_metadata["document_text_status"] == "extracted"
            assert "extracted_text" not in raw.media_metadata

        await engine.dispose()

    asyncio.run(run())


def test_legacy_program_table_gets_nullable_subject_column():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as connection:
            await connection.exec_driver_sql(
                "CREATE TABLE programs ("
                "id INTEGER PRIMARY KEY, title VARCHAR(255) NOT NULL, "
                "description TEXT, guide TEXT, links TEXT, created_at DATETIME)"
            )
            await connection.exec_driver_sql(
                "CREATE TABLE raw_contents ("
                "id INTEGER PRIMARY KEY, channel_id INTEGER NOT NULL, "
                "message_id BIGINT NOT NULL, message_date DATETIME, "
                "text TEXT NOT NULL DEFAULT '', media_type VARCHAR(30), "
                "file_id VARCHAR(1024), file_unique_id VARCHAR(255), "
                "links JSON, media_metadata JSON, "
                "status VARCHAR(20) NOT NULL DEFAULT 'uncategorized')"
            )
            await connection.exec_driver_sql(
                "CREATE TABLE categorized_contents ("
                "id INTEGER PRIMARY KEY, raw_content_id INTEGER NOT NULL, "
                "direction_id INTEGER NOT NULL, subject_id INTEGER NOT NULL, "
                "program_id INTEGER NOT NULL, categorized_at DATETIME)"
            )
            await connection.run_sync(Base.metadata.create_all)
            await connection.run_sync(_migrate_catalog_columns)
            columns = await connection.run_sync(
                lambda sync_connection: {
                    column["name"]
                    for column in inspect(sync_connection).get_columns("programs")
                }
            )
            assert "subject_id" in columns
            raw_columns = await connection.run_sync(
                lambda sync_connection: {
                    column["name"]
                    for column in inspect(sync_connection).get_columns("raw_contents")
                }
            )
            categorized_columns = await connection.run_sync(
                lambda sync_connection: {
                    column["name"]
                    for column in inspect(sync_connection).get_columns(
                        "categorized_contents"
                    )
                }
            )
            assert {"title", "description"} <= raw_columns
            assert "link_contexts" in raw_columns
            assert {
                "language_code",
                "subject_category",
                "is_classified",
            } <= raw_columns
            assert "language_code" in categorized_columns
        await engine.dispose()

    asyncio.run(run())


def test_legacy_channel_history_cursor_is_removed():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "CREATE TABLE channels ("
                    "id INTEGER PRIMARY KEY, "
                    "telegram_chat_id BIGINT NOT NULL, "
                    "history_cursor BIGINT NOT NULL DEFAULT 0)"
                )
            )
            await connection.run_sync(_migrate_catalog_columns)
            columns = {
                column["name"]
                for column in await connection.run_sync(
                    lambda sync_connection: inspect(sync_connection).get_columns(
                        "channels"
                    )
                )
            }
            assert "history_cursor" not in columns
            assert "has_protected_content" in columns
        await engine.dispose()

    asyncio.run(run())


def test_library_grouping_metadata_drives_live_catalog_classification(monkeypatch):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        factory = async_sessionmaker(
            engine,
            class_=AsyncSession,
            expire_on_commit=False,
        )
        monkeypatch.setattr(channel_catalog, "async_session", factory)

        await channel_catalog.store_indexed_message(
            IndexedMessage(
                telegram_chat_id=-100123,
                channel_title="Mechanics",
                channel_username="mechanics",
                message_id=42,
                message_date=datetime.now(timezone.utc),
                text="Gidravlika",
                media_type="document",
                file_id="file-id",
                file_unique_id="unique-id",
                media_metadata={
                    "library_grouping": {
                        "language": "ru",
                        "subject_category": "Fluid & Gas Mechanics",
                    }
                },
            )
        )
        async with factory() as session:
            raw = (await session.execute(select(RawContent))).scalar_one()
            assert raw.language_code == "ru"
            assert raw.subject_category == "Fluid & Gas Mechanics"
        await engine.dispose()

    asyncio.run(run())
