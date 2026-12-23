from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from aiogram.types import Message
from sqlalchemy import case, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from database.engine import async_session
from database.models import Channel, RawContent
from services.classification.classifier import classify_raw_content
from services.link_parser import extract_link_contexts
from services.mechanics_catalog import sync_raw_content_catalog
BOT_MEDIA_FIELDS = (
    ("photo", "photo"),
    ("video", "video"),
    ("document", "document"),
    ("audio", "audio"),
    ("animation", "animation"),
    ("voice", "voice"),
    ("video_note", "video_note"),
)


@dataclass(frozen=True)
class IndexedMessage:
    telegram_chat_id: int
    channel_title: str | None
    channel_username: str | None
    message_id: int
    message_date: datetime | None
    text: str
    media_type: str | None
    file_id: str | None
    file_unique_id: str | None
    links: list[str] = field(default_factory=list)
    link_contexts: list[dict[str, str]] = field(default_factory=list)
    media_metadata: dict[str, Any] = field(default_factory=dict)
    has_protected_content: bool = False
    title: str | None = None
    extracted_text: str | None = None
    document_text_status: str | None = None


def extract_links(text: str, entities: tuple[Any, ...] | list[Any] | None = None) -> list[str]:
    return [item["url"] for item in extract_link_contexts(text, entities)]


def extract_bot_message(message: Message) -> IndexedMessage:
    text = message.text or message.caption or ""
    file_object: Any | None = None
    media_type: str | None = None

    for field_name, media_name in BOT_MEDIA_FIELDS:
        value = getattr(message, field_name, None)
        if value is not None:
            file_object = value[-1] if field_name == "photo" else value
            media_type = media_name
            break

    metadata: dict[str, Any] = {}
    if file_object is not None:
        for name in ("file_name", "mime_type", "file_size", "duration", "width", "height"):
            value = getattr(file_object, name, None)
            if isinstance(value, (str, int, float, bool)):
                metadata[name] = value

    group_id = getattr(message, "media_group_id", None)
    if group_id is not None:
        metadata["media_group_id"] = str(group_id)

    entities = tuple(message.entities or ()) + tuple(message.caption_entities or ())
    link_contexts = extract_link_contexts(text, entities)
    return IndexedMessage(
        telegram_chat_id=message.chat.id,
        channel_title=message.chat.title,
        channel_username=message.chat.username,
        message_id=message.message_id,
        message_date=message.date,
        text=text,
        media_type=media_type,
        file_id=getattr(file_object, "file_id", None),
        file_unique_id=getattr(file_object, "file_unique_id", None),
        links=[item["url"] for item in link_contexts],
        link_contexts=link_contexts,
        media_metadata=metadata,
        has_protected_content=bool(
            getattr(message.chat, "has_protected_content", False)
        ),
        title=suggest_title(text, metadata, message.message_id),
    )


def suggest_title(text: str, metadata: dict[str, Any], message_id: int) -> str:
    file_name = metadata.get("file_name")
    if isinstance(file_name, str) and file_name.strip():
        return file_name.strip()[:500]
    first_line = next((line.strip() for line in text.splitlines() if line.strip()), "")
    return first_line[:500] or f"Telegram post {message_id}"


def _dialect_insert(session: AsyncSession, model: type[Channel] | type[RawContent]):
    dialect_name = session.get_bind().dialect.name
    if dialect_name == "sqlite":
        return sqlite_insert(model)
    if dialect_name == "postgresql":
        return postgres_insert(model)
    raise RuntimeError(f"Unsupported database dialect for idempotent ingestion: {dialect_name}")


async def store_indexed_message(item: IndexedMessage) -> None:
    async with async_session() as session:
        channel_insert = _dialect_insert(session, Channel).values(
            telegram_chat_id=item.telegram_chat_id,
            title=item.channel_title,
            username=item.channel_username,
            has_protected_content=item.has_protected_content,
        )
        await session.execute(
            channel_insert.on_conflict_do_update(
                index_elements=[Channel.telegram_chat_id],
                set_={
                    "title": channel_insert.excluded.title,
                    "username": channel_insert.excluded.username,
                    "has_protected_content": case(
                        (
                            or_(
                                Channel.has_protected_content,
                                channel_insert.excluded.has_protected_content,
                            ),
                            True,
                        ),
                        else_=False,
                    ),
                },
            )
        )
        channel_id_result = await session.execute(
            select(Channel.id).where(
                Channel.telegram_chat_id == item.telegram_chat_id
            )
        )
        channel_id = channel_id_result.scalar_one()

        existing_content = await session.scalar(
            select(RawContent).where(
                RawContent.channel_id == channel_id,
                RawContent.message_id == item.message_id,
            )
        )
        media_metadata = dict(existing_content.media_metadata or {}) if existing_content else {}
        media_metadata.update(item.media_metadata)
        if item.document_text_status is not None:
            media_metadata["document_text_status"] = item.document_text_status

        content_insert = _dialect_insert(session, RawContent).values(
            channel_id=channel_id,
            message_id=item.message_id,
            message_date=item.message_date,
            title=item.title or suggest_title(
                item.text,
                item.media_metadata,
                item.message_id,
            ),
            description=item.text or None,
            text=item.text,
            extracted_text=item.extracted_text,
            media_type=item.media_type,
            file_id=item.file_id,
            file_unique_id=item.file_unique_id,
            links=item.links,
            link_contexts=item.link_contexts,
            media_metadata=media_metadata,
        )
        await session.execute(
            content_insert.on_conflict_do_update(
                index_elements=[RawContent.channel_id, RawContent.message_id],
                set_={
                    "message_date": content_insert.excluded.message_date,
                    "title": func.coalesce(RawContent.title, content_insert.excluded.title),
                    "description": func.coalesce(
                        RawContent.description,
                        content_insert.excluded.description,
                    ),
                    "text": content_insert.excluded.text,
                    "extracted_text": func.coalesce(
                        content_insert.excluded.extracted_text,
                        RawContent.extracted_text,
                    ),
                    "media_type": content_insert.excluded.media_type,
                    "file_id": func.coalesce(
                        content_insert.excluded.file_id, RawContent.file_id
                    ),
                    "file_unique_id": func.coalesce(
                        content_insert.excluded.file_unique_id,
                        RawContent.file_unique_id,
                    ),
                    "links": content_insert.excluded.links,
                    "link_contexts": content_insert.excluded.link_contexts,
                    "media_metadata": content_insert.excluded.media_metadata,
                },
            )
        )

        await session.execute(
            update(Channel)
            .where(Channel.id == channel_id)
            .values(
                last_message_id=case(
                    (Channel.last_message_id < item.message_id, item.message_id),
                    else_=Channel.last_message_id,
                )
            )
        )
        stored_content = await session.scalar(
            select(RawContent).where(
                RawContent.channel_id == channel_id,
                RawContent.message_id == item.message_id,
            )
        )
        if stored_content is None:
            raise RuntimeError(
                "Indexed channel message was not persisted before classification."
            )
        if stored_content.status != "categorized" and (
            not stored_content.is_classified or item.extracted_text
        ):
            classify_raw_content(
                stored_content,
                item.extracted_text or stored_content.extracted_text,
            )
            grouping = media_metadata.get("library_grouping")
            if isinstance(grouping, dict):
                category = grouping.get("subject_category")
                if category in {
                    "Theoretical Mechanics",
                    "Fluid & Gas Mechanics",
                    "Solid Mechanics & Elasticity",
                    "Strength of Materials",
                    "Applied & Engineering Mechanics",
                    "Quantum & Relativistic Mechanics",
                }:
                    stored_content.subject_category = category
                language = grouping.get("language")
                language_codes = {"uz": "uz_latn", "eng": "en", "ru": "ru"}
                if language in language_codes:
                    stored_content.language_code = language_codes[language]
            channel = await session.get(Channel, channel_id)
            if channel is None:
                raise RuntimeError(
                    "Indexed channel metadata disappeared before catalog linking."
                )
            await sync_raw_content_catalog(session, stored_content, channel)
        await session.commit()
