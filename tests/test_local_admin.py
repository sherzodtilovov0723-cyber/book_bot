import asyncio

from aiohttp.test_utils import TestClient, TestServer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import local_admin
from config import config
from database.models import (
    Base,
    CategorizedContent,
    Channel,
    Direction,
    Program,
    RawContent,
    Subject,
    User,
)
from services.classification import pipeline
from local_admin import create_app, start_local_admin


def test_local_dashboard_is_public_html_but_api_requires_key():
    async def run():
        app = create_app("test-secret", bot=object())
        client = TestClient(TestServer(app, host="127.0.0.1"))
        await client.start_server()
        try:
            page = await client.get("/")
            assert page.status == 200
            assert "Book Bot Admin" in await page.text()

            unauthorized = await client.get("/api/dashboard")
            assert unauthorized.status == 401

            forbidden_origin = await client.get(
                "/api/broadcast",
                headers={
                    "Authorization": "Bearer test-secret",
                    "Origin": "http://attacker.example",
                },
            )
            assert forbidden_origin.status == 403
        finally:
            await client.close()

    asyncio.run(run())


def test_local_admin_requires_configured_password(monkeypatch):
    async def run():
        monkeypatch.setattr(config, "ADMIN_IDS", [7996871986])
        monkeypatch.setattr(config, "LOCAL_ADMIN_PASSWORD", "")

        try:
            await start_local_admin(bot=object())
        except RuntimeError as error:
            assert "LOCAL_ADMIN_PASSWORD" in str(error)
        else:
            raise AssertionError("Admin server started without a configured password")

    asyncio.run(run())


def test_local_admin_crud_and_broadcast_targets(monkeypatch):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        session_factory = async_sessionmaker(
            engine,
            class_=AsyncSession,
            expire_on_commit=False,
        )
        monkeypatch.setattr(local_admin, "async_session", session_factory)

        async with session_factory() as session:
            session.add_all([
                User(telegram_id=config.ADMIN_IDS[0], full_name="Admin"),
                User(telegram_id=987654321, full_name="Reader"),
            ])
            await session.commit()

        broadcast_targets = []

        async def fake_broadcast(_bot, recipient_ids, text):
            broadcast_targets.extend(recipient_ids)
            assert text == "Hello readers"
            return len(recipient_ids), {}

        monkeypatch.setattr(local_admin, "send_broadcast", fake_broadcast)
        client = TestClient(TestServer(create_app("test-secret", bot=object()), host="127.0.0.1"))
        await client.start_server()
        headers = {"Authorization": "Bearer test-secret"}
        try:
            response = await client.get("/api/users", headers=headers)
            assert response.status == 200
            users = await response.json()
            assert users["total"] == 2
            assert {user["telegram_id"] for user in users["items"]} == {
                config.ADMIN_IDS[0],
                987654321,
            }

            response = await client.post(
                "/api/categories",
                headers=headers,
                json={"name": "Engineering", "type": "direction"},
            )
            assert response.status == 201
            direction = await response.json()

            response = await client.post(
                "/api/categories",
                headers=headers,
                json={
                    "name": "Mechanics",
                    "type": "subject",
                    "parent_id": direction["id"],
                },
            )
            assert response.status == 201
            subject = await response.json()

            response = await client.post(
                "/api/books",
                headers=headers,
                json={
                    "title": "Engineering Book",
                    "category_id": subject["id"],
                    "language_code": "en",
                    "resource_url": "https://example.com/book.pdf",
                },
            )
            assert response.status == 201
            book = await response.json()

            response = await client.patch(
                f"/api/books/{book['id']}",
                headers=headers,
                json={"title": "Updated Book", "language_code": "ru"},
            )
            assert response.status == 200
            assert (await response.json())["title"] == "Updated Book"

            response = await client.post(
                "/api/programs",
                headers=headers,
                json={
                    "title": "CAD",
                    "description": "Design tool",
                    "guide": "Read the guide",
                    "links": "Official | https://example.com",
                },
            )
            assert response.status == 201
            program = await response.json()
            response = await client.patch(
                f"/api/programs/{program['id']}",
                headers=headers,
                json={"guide": "Updated guide"},
            )
            assert (await response.json())["guide"] == "Updated guide"

            response = await client.post(
                "/api/broadcast",
                headers=headers,
                json={"text": "Hello readers"},
            )
            assert response.status == 200
            assert broadcast_targets == [987654321]

            response = await client.delete(
                f"/api/books/{book['id']}",
                headers=headers,
            )
            assert response.status == 200
            response = await client.delete(
                f"/api/categories/{subject['id']}",
                headers=headers,
            )
            assert response.status == 200
            response = await client.delete(
                f"/api/categories/{direction['id']}",
                headers=headers,
            )
            assert response.status == 200
            response = await client.delete(
                f"/api/programs/{program['id']}",
                headers=headers,
            )
            assert response.status == 200
        finally:
            await client.close()
            await engine.dispose()

    asyncio.run(run())


def test_local_admin_lists_edits_classifies_and_deletes_channel_content(monkeypatch):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        session_factory = async_sessionmaker(
            engine,
            class_=AsyncSession,
            expire_on_commit=False,
        )
        monkeypatch.setattr(local_admin, "async_session", session_factory)

        async with session_factory() as session:
            channel = Channel(telegram_chat_id=-10012345, title="Books", username="books")
            direction = Direction(title="Science")
            session.add_all([channel, direction])
            await session.flush()
            subject = Subject(direction_id=direction.id, title="Physics")
            session.add(subject)
            await session.flush()
            program = Program(title="Mechanics", subject_id=subject.id)
            raw = RawContent(
                channel_id=channel.id,
                message_id=7,
                title="mechanics.pdf",
                description="Original caption",
                text="Original caption",
                media_type="document",
                links=["https://example.com/guide"],
                link_contexts=[
                    {"url": "https://example.com/guide", "context": "Read the manual"}
                ],
                media_metadata={"file_name": "mechanics.pdf"},
            )
            session.add_all([program, raw])
            await session.commit()
            raw_id = raw.id
            direction_id = direction.id
            subject_id = subject.id
            program_id = program.id
            other_direction = Direction(title="Arts")
            session.add(other_direction)
            await session.flush()
            other_subject = Subject(
                direction_id=other_direction.id,
                title="Drawing",
            )
            session.add(other_subject)
            await session.commit()
            other_subject_id = other_subject.id

        client = TestClient(
            TestServer(create_app("test-secret", bot=object()), host="127.0.0.1")
        )
        await client.start_server()
        headers = {"Authorization": "Bearer test-secret"}
        try:
            response = await client.get(
                "/api/raw-content?status=uncategorized",
                headers=headers,
            )
            assert response.status == 200
            listed = await response.json()
            assert listed["total"] == 1
            item = listed["items"][0]
            assert item["title"] == "mechanics.pdf"
            assert item["file_name"] == "mechanics.pdf"
            assert item["channel_post_url"] == "https://t.me/books/7"
            assert item["links"] == ["https://example.com/guide"]
            assert item["link_contexts"] == [
                {"url": "https://example.com/guide", "context": "Read the manual"}
            ]
            assert item["resource_types"] == ["file", "link"]

            response = await client.get(
                "/api/raw-content?status=uncategorized&kind=file",
                headers=headers,
            )
            assert response.status == 200
            assert (await response.json())["total"] == 1
            response = await client.get(
                "/api/raw-content?status=uncategorized&kind=link",
                headers=headers,
            )
            assert response.status == 200
            assert (await response.json())["total"] == 1

            response = await client.post(
                "/api/catalog/directions",
                headers=headers,
                json={"title": "Computing"},
            )
            assert response.status == 201
            new_direction = await response.json()
            response = await client.post(
                "/api/catalog/subjects",
                headers=headers,
                json={"title": "Algorithms", "direction_id": new_direction["id"]},
            )
            assert response.status == 201

            response = await client.patch(
                f"/api/raw-content/{raw_id}",
                headers=headers,
                json={
                    "title": "Invalid classification",
                    "direction_id": direction_id,
                    "subject_id": other_subject_id,
                    "program_id": program_id,
                    "language_code": "ru",
                },
            )
            assert response.status == 400

            response = await client.patch(
                f"/api/raw-content/{raw_id}",
                headers=headers,
                json={
                    "title": "Mechanics guide",
                    "description": "Edited description",
                    "direction_id": direction_id,
                    "subject_id": subject_id,
                    "program_id": program_id,
                    "language_code": "ru",
                },
            )
            assert response.status == 200
            updated = await response.json()
            assert updated["title"] == "Mechanics guide"
            assert updated["description"] == "Edited description"
            assert updated["language_code"] == "ru"
            assert updated["status"] == "categorized"

            async with session_factory() as session:
                categorized = await session.get(CategorizedContent, 1)
                assert categorized is not None
                assert categorized.language_code == "ru"
                categorized.program_id = program_id
                await session.commit()

            response = await client.patch(
                f"/api/programs/{program_id}",
                headers=headers,
                json={
                    "title": "Independent CAD software",
                    "links": "Official | https://example.com/cad",
                },
            )
            assert response.status == 200
            updated_program = await response.json()
            assert updated_program["title"] == "Independent CAD software"
            assert updated_program["subject_id"] is None
            assert updated_program["links"] == "Official | https://example.com/cad"

            response = await client.delete(
                f"/api/programs/{program_id}",
                headers=headers,
            )
            assert response.status == 200
            async with session_factory() as session:
                categorized = await session.get(CategorizedContent, 1)
                assert categorized is not None
                assert categorized.program_id is None

            response = await client.delete(
                f"/api/raw-content/{raw_id}",
                headers=headers,
            )
            assert response.status == 200
            async with session_factory() as session:
                assert await session.get(RawContent, raw_id) is None
                assert await session.get(CategorizedContent, 1) is None

        finally:
            await client.close()
            await engine.dispose()

    asyncio.run(run())


def test_dashboard_retry_classifies_uncategorized_channel_documents(monkeypatch):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        session_factory = async_sessionmaker(
            engine,
            class_=AsyncSession,
            expire_on_commit=False,
        )
        monkeypatch.setattr(local_admin, "async_session", session_factory)
        monkeypatch.setattr(pipeline, "async_session", session_factory)
        async with session_factory() as session:
            channel = Channel(telegram_chat_id=-1007654321, title="Mechanics")
            session.add(channel)
            await session.flush()
            session.add(
                RawContent(
                    channel_id=channel.id,
                    message_id=10,
                    title="fluid_mechanics.pdf",
                    text="Textbook",
                    extracted_text="Introduction to fluid mechanics",
                    media_type="document",
                    media_metadata={"file_name": "fluid_mechanics.pdf"},
                    language_code="unknown",
                    subject_category="Uncategorized",
                    is_classified=True,
                )
            )
            await session.commit()

        client = TestClient(
            TestServer(create_app("test-secret", bot=object()), host="127.0.0.1")
        )
        await client.start_server()
        try:
            response = await client.post(
                "/api/classification/retry",
                headers={"Authorization": "Bearer test-secret"},
            )
            assert response.status == 200
            result = await response.json()
            assert result["processed"] == 1
            assert result["uncategorized"] == 0

            async with session_factory() as session:
                raw = await session.scalar(select(RawContent))
                assert raw.subject_category == "Fluid & Gas Mechanics"
                assert raw.language_code == "en"
        finally:
            await client.close()
            await engine.dispose()

    asyncio.run(run())
