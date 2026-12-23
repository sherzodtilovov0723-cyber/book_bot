from __future__ import annotations

import asyncio
import hmac
from html import escape
from pathlib import Path
from urllib.parse import urlsplit

from aiohttp import web
from aiogram import Bot
from aiogram.types import BufferedInputFile, InlineKeyboardButton, InlineKeyboardMarkup
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from config import config
from database.engine import async_session, init_db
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
    User,
)
from services.admin_utils import build_channel_post_caption
from services.broadcast import send_broadcast
from services.classification.pipeline import classify_pending_resources
from services.mechanics_catalog import SECTIONS, sync_raw_content_catalog
from services.program_utils import parse_program_links

BASE_DIR = Path(__file__).resolve().parent
HTML_PATH = BASE_DIR / "web_admin" / "index.html"
ACCESS_TOKEN_KEY = web.AppKey("access_token", str)
BOT_KEY = web.AppKey("bot", Bot)


@web.middleware
async def local_auth_middleware(
    request: web.Request,
    handler,
) -> web.StreamResponse:
    host = request.host.split(":", maxsplit=1)[0].strip("[]").lower()
    if host not in {"127.0.0.1", "localhost"}:
        raise web.HTTPForbidden(text="Localhost access only")

    if request.path.startswith("/api/"):
        origin = request.headers.get("Origin")
        if origin:
            if urlsplit(origin).netloc.lower() != request.host.lower():
                raise web.HTTPForbidden(text="Cross-origin requests are not allowed")
        token = request.headers.get("Authorization", "")
        if not token.startswith("Bearer ") or not hmac.compare_digest(
            token[7:], request.app[ACCESS_TOKEN_KEY]
        ):
            raise web.HTTPUnauthorized(text="Invalid or missing local access key")

    try:
        response = await handler(request)
    except web.HTTPException as error:
        if request.path.startswith("/api/"):
            return web.json_response(
                {"error": error.text or error.reason},
                status=error.status,
            )
        raise
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' data:; "
        "style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; "
        "connect-src 'self'; form-action 'self'; frame-ancestors 'none'"
    )
    return response


def json_error(message: str, status: int = 400) -> web.Response:
    return web.json_response({"error": message}, status=status)


async def read_json(request: web.Request) -> dict:
    try:
        payload = await request.json()
    except (web.HTTPBadRequest, ValueError):
        raise web.HTTPBadRequest(text="Request body must be valid JSON") from None
    if not isinstance(payload, dict):
        raise web.HTTPBadRequest(text="Request body must be a JSON object")
    return payload


def clean_text(payload: dict, key: str, *, required: bool = False) -> str | None:
    value = payload.get(key)
    if value is None:
        if required:
            raise web.HTTPBadRequest(text=f"{key} is required")
        return None
    if not isinstance(value, str):
        raise web.HTTPBadRequest(text=f"{key} must be text")
    value = value.strip()
    if required and not value:
        raise web.HTTPBadRequest(text=f"{key} must not be empty")
    return value or None


def category_type_from_param(value: str) -> CategoryType:
    try:
        return CategoryType(value)
    except ValueError:
        raise web.HTTPBadRequest(text="Unknown category type") from None


def serialize_category(category: Category, translations: list[CategoryTranslation]) -> dict:
    return {
        "id": category.id,
        "slug": category.slug,
        "type": category.category_type.value,
        "parent_id": category.parent_id,
        "translations": {item.language_code: item.name for item in translations},
    }


def serialize_book(
    book: Book,
    translation: BookTranslation,
    category: Category | None,
) -> dict:
    return {
        "id": translation.id,
        "book_id": book.id,
        "title": translation.title,
        "language_code": translation.language_code,
        "author": translation.author,
        "file_id": translation.file_id,
        "channel_post_url": translation.channel_post_url,
        "category_id": book.category_id,
        "category_name": category.slug if category else None,
    }


def serialize_program(program: Program) -> dict:
    return {
        "id": program.id,
        "title": program.title,
        "subject_id": program.subject_id,
        "description": program.description,
        "guide": program.guide,
        "links": program.links,
    }


def serialize_raw_content(
    raw: RawContent,
    channel: Channel,
    categorized: CategorizedContent | None,
    direction: Direction | None,
    subject: Subject | None,
    program: Program | None,
) -> dict:
    channel_id = str(channel.telegram_chat_id)
    if channel.username:
        post_url = f"https://t.me/{channel.username}/{raw.message_id}"
    elif channel_id.startswith("-100"):
        post_url = f"https://t.me/c/{channel_id[4:]}/{raw.message_id}"
    else:
        post_url = None
    return {
        "id": raw.id,
        "message_id": raw.message_id,
        "message_date": raw.message_date.isoformat() if raw.message_date else None,
        "title": raw.title or raw.text.splitlines()[0][:500] if raw.text else raw.title,
        "description": raw.description if raw.description is not None else raw.text,
        "text": raw.text,
        "media_type": raw.media_type,
        "file_id": raw.file_id,
        "file_name": (raw.media_metadata or {}).get("file_name"),
        "links": raw.links or [],
        "link_contexts": raw.link_contexts or [],
        "resource_types": [
            kind
            for kind, present in (
                ("file", raw.media_type is not None),
                ("link", bool(raw.links)),
            )
            if present
        ],
        "media_metadata": raw.media_metadata or {},
        "document_text_status": (raw.media_metadata or {}).get(
            "document_text_status"
        ),
        "status": raw.status,
        "is_classified": raw.is_classified,
        "subject_category": raw.subject_category,
        "detected_language_code": raw.language_code,
        "channel_title": channel.title or channel_id,
        "channel_post_url": post_url,
        "direction_id": categorized.direction_id if categorized else None,
        "direction_title": direction.title if direction else None,
        "subject_id": categorized.subject_id if categorized else None,
        "subject_title": subject.title if subject else None,
        "program_id": categorized.program_id if categorized else None,
        "program_title": program.title if program else None,
        "language_code": categorized.language_code if categorized else raw.language_code,
    }


async def index(_request: web.Request) -> web.FileResponse:
    return web.FileResponse(HTML_PATH)


async def dashboard(_request: web.Request) -> web.Response:
    async with async_session() as session:
        users = await session.scalar(select(func.count()).select_from(User))
        directions = await session.scalar(
            select(func.count()).select_from(Category).where(
                Category.category_type == CategoryType.DIRECTION
            )
        )
        subjects = await session.scalar(
            select(func.count()).select_from(Category).where(
                Category.category_type == CategoryType.SUBJECT
            )
        )
        books = await session.scalar(select(func.count()).select_from(Book))
        translations = await session.scalar(
            select(func.count()).select_from(BookTranslation)
        )
        programs = await session.scalar(select(func.count()).select_from(Program))
        raw_contents = await session.scalar(
            select(func.count()).select_from(RawContent)
        )
        uncategorized = await session.scalar(
            select(func.count()).select_from(RawContent).where(
                RawContent.status == "uncategorized"
            )
        )
        uncategorized_files = await session.scalar(
            select(func.count()).select_from(RawContent).where(
                RawContent.status == "uncategorized",
                RawContent.media_type.is_not(None),
            )
        )
        uncategorized_links = await session.scalar(
            select(func.count()).select_from(RawContent).where(
                RawContent.status == "uncategorized",
                RawContent.links != [],
            )
        )
    return web.json_response({
        "users": users or 0,
        "directions": directions or 0,
        "subjects": subjects or 0,
        "books": books or 0,
        "translations": translations or 0,
        "programs": programs or 0,
        "raw_contents": raw_contents or 0,
        "uncategorized": uncategorized or 0,
        "uncategorized_files": uncategorized_files or 0,
        "uncategorized_links": uncategorized_links or 0,
    })


async def list_users(request: web.Request) -> web.Response:
    try:
        offset = max(0, int(request.query.get("offset", "0")))
        limit = min(100, max(1, int(request.query.get("limit", "50"))))
    except ValueError:
        raise web.HTTPBadRequest(text="offset and limit must be integers") from None

    async with async_session() as session:
        rows = (
            await session.execute(
                select(User)
                .order_by(User.created_at.desc(), User.id.desc())
                .offset(offset)
                .limit(limit)
            )
        ).scalars().all()
        total = await session.scalar(select(func.count()).select_from(User))
    return web.json_response({
        "items": [
            {
                "id": user.id,
                "telegram_id": user.telegram_id,
                "full_name": user.full_name,
                "username": user.username,
                "language_code": user.language_code,
                "created_at": user.created_at.isoformat() if user.created_at else None,
            }
            for user in rows
        ],
        "total": total or 0,
        "offset": offset,
        "limit": limit,
    })


async def catalog_options(_request: web.Request) -> web.Response:
    async with async_session() as session:
        directions = (
            await session.execute(select(Direction).order_by(Direction.title))
        ).scalars().all()
        subjects = (
            await session.execute(select(Subject).order_by(Subject.title))
        ).scalars().all()
    return web.json_response({
        "directions": [
            {"id": item.id, "title": item.title} for item in directions
        ],
        "subjects": [
            {
                "id": item.id,
                "title": item.title,
                "direction_id": item.direction_id,
            }
            for item in subjects
        ],
    })


async def create_direction(request: web.Request) -> web.Response:
    payload = await read_json(request)
    title = clean_text(payload, "title", required=True)
    if len(title) > 255:
        raise web.HTTPBadRequest(text="title must be at most 255 characters")
    async with async_session() as session:
        direction = Direction(title=title)
        session.add(direction)
        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()
            raise web.HTTPConflict(text="This direction already exists") from None
        return web.json_response(
            {"id": direction.id, "title": direction.title},
            status=201,
        )


async def create_subject(request: web.Request) -> web.Response:
    payload = await read_json(request)
    title = clean_text(payload, "title", required=True)
    if len(title) > 255:
        raise web.HTTPBadRequest(text="title must be at most 255 characters")
    direction_id = payload.get("direction_id")
    if type(direction_id) is not int:
        raise web.HTTPBadRequest(text="direction_id must be an integer")
    async with async_session() as session:
        direction = await session.get(Direction, direction_id)
        if direction is None:
            raise web.HTTPBadRequest(text="Selected direction does not exist")
        subject = Subject(direction_id=direction.id, title=title)
        session.add(subject)
        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()
            raise web.HTTPConflict(text="This subject already exists in the direction") from None
        return web.json_response({
            "id": subject.id,
            "title": subject.title,
            "direction_id": subject.direction_id,
        }, status=201)


async def list_raw_contents(request: web.Request) -> web.Response:
    status = request.query.get("status", "uncategorized")
    if status not in {"all", "uncategorized", "categorized"}:
        raise web.HTTPBadRequest(text="Unknown raw-content status")
    kind = request.query.get("kind", "all")
    if kind not in {"all", "file", "link"}:
        raise web.HTTPBadRequest(text="Unknown raw-content kind")
    language = request.query.get("language", "all")
    if language != "all" and language not in {*config.SUPPORTED_LANGUAGES, "unknown"}:
        raise web.HTTPBadRequest(text="Unknown language filter")
    section = request.query.get("section", "all")
    valid_sections = {"all", "Uncategorized", *(item.title for item in SECTIONS)}
    if section not in valid_sections:
        raise web.HTTPBadRequest(text="Unknown mechanics section filter")
    try:
        offset = max(0, int(request.query.get("offset", "0")))
        limit = min(100, max(1, int(request.query.get("limit", "50"))))
    except ValueError:
        raise web.HTTPBadRequest(text="offset and limit must be integers") from None

    statement = (
        select(
            RawContent,
            Channel,
            CategorizedContent,
            Direction,
            Subject,
            Program,
        )
        .join(Channel, Channel.id == RawContent.channel_id)
        .outerjoin(
            CategorizedContent,
            CategorizedContent.raw_content_id == RawContent.id,
        )
        .outerjoin(Direction, Direction.id == CategorizedContent.direction_id)
        .outerjoin(Subject, Subject.id == CategorizedContent.subject_id)
        .outerjoin(Program, Program.id == CategorizedContent.program_id)
        .order_by(RawContent.message_date.desc(), RawContent.id.desc())
        .offset(offset)
        .limit(limit)
    )
    count_statement = select(func.count()).select_from(RawContent)
    if status != "all":
        statement = statement.where(RawContent.status == status)
        count_statement = count_statement.where(RawContent.status == status)
    if kind == "file":
        statement = statement.where(RawContent.media_type.is_not(None))
        count_statement = count_statement.where(RawContent.media_type.is_not(None))
    elif kind == "link":
        statement = statement.where(RawContent.links != [])
        count_statement = count_statement.where(RawContent.links != [])
    if language != "all":
        statement = statement.where(RawContent.language_code == language)
        count_statement = count_statement.where(RawContent.language_code == language)
    if section != "all":
        statement = statement.where(RawContent.subject_category == section)
        count_statement = count_statement.where(RawContent.subject_category == section)

    async with async_session() as session:
        rows = (await session.execute(statement)).all()
        total = await session.scalar(count_statement)
    return web.json_response({
        "items": [
            serialize_raw_content(raw, channel, categorized, direction, subject, program)
            for raw, channel, categorized, direction, subject, program in rows
        ],
        "total": total or 0,
        "offset": offset,
        "limit": limit,
    })


async def update_raw_content(request: web.Request) -> web.Response:
    raw_content_id = int(request.match_info["raw_content_id"])
    payload = await read_json(request)
    title = clean_text(payload, "title", required=True)
    description_value = payload.get("description", "")
    if not isinstance(description_value, str):
        raise web.HTTPBadRequest(text="description must be text")
    description = description_value.strip()
    if len(title) > 500:
        raise web.HTTPBadRequest(text="title must be at most 500 characters")
    if len(description) > 10000:
        raise web.HTTPBadRequest(text="description must be at most 10000 characters")
    language = clean_text(payload, "language_code", required=True)
    if language not in {*config.SUPPORTED_LANGUAGES, "unknown"}:
        raise web.HTTPBadRequest(text="Unsupported language")

    ids: dict[str, int] = {}
    for field in ("direction_id", "subject_id"):
        value = payload.get(field)
        if type(value) is not int:
            raise web.HTTPBadRequest(text=f"{field} must be an integer")
        ids[field] = value

    async with async_session() as session:
        raw = await session.get(RawContent, raw_content_id)
        if raw is None:
            raise web.HTTPNotFound(text="Raw content not found")
        direction = await session.get(Direction, ids["direction_id"])
        subject = await session.get(Subject, ids["subject_id"])
        if direction is None:
            raise web.HTTPBadRequest(text="Selected direction does not exist")
        if subject is None or subject.direction_id != direction.id:
            raise web.HTTPBadRequest(text="Selected subject does not belong to this direction")
        categorized = await session.scalar(
            select(CategorizedContent).where(
                CategorizedContent.raw_content_id == raw.id
            )
        )
        if categorized is None:
            categorized = CategorizedContent(raw_content_id=raw.id)
            session.add(categorized)
        categorized.direction_id = direction.id
        categorized.subject_id = subject.id
        categorized.program_id = None
        categorized.language_code = language
        raw.title = title
        raw.description = description
        raw.language_code = language
        raw.subject_category = subject.title
        raw.is_classified = True
        raw.status = "categorized"
        channel = await session.get(Channel, raw.channel_id)
        if channel is None:
            raise web.HTTPInternalServerError(text="Channel for raw content not found")
        await sync_raw_content_catalog(session, raw, channel)
        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()
            raise web.HTTPConflict(text="Raw content could not be categorized") from None
        return web.json_response(
            serialize_raw_content(raw, channel, categorized, direction, subject, None)
        )


async def delete_raw_content(request: web.Request) -> web.Response:
    raw_content_id = int(request.match_info["raw_content_id"])
    async with async_session() as session:
        raw = await session.get(RawContent, raw_content_id)
        if raw is None:
            raise web.HTTPNotFound(text="Raw content not found")
        await session.delete(raw)
        await session.commit()
    return web.json_response({"ok": True})


async def list_categories(request: web.Request) -> web.Response:
    type_filter = request.query.get("type")
    statement = select(Category).order_by(Category.id)
    if type_filter:
        statement = statement.where(
            Category.category_type == category_type_from_param(type_filter)
        )
    async with async_session() as session:
        categories = (await session.execute(statement)).scalars().all()
        rows = (
            await session.execute(
                select(CategoryTranslation).where(
                    CategoryTranslation.category_id.in_(
                        [item.id for item in categories]
                    )
                )
            )
        ).scalars().all() if categories else []
    by_category: dict[int, list[CategoryTranslation]] = {}
    for row in rows:
        by_category.setdefault(row.category_id, []).append(row)
    return web.json_response([
        serialize_category(category, by_category.get(category.id, []))
        for category in categories
    ])


async def create_category(request: web.Request) -> web.Response:
    payload = await read_json(request)
    title = clean_text(payload, "name", required=True)
    category_type = category_type_from_param(payload.get("type", ""))
    parent_id = payload.get("parent_id")
    if category_type == CategoryType.DIRECTION:
        parent_id = None
    elif category_type == CategoryType.SUBJECT:
        if not isinstance(parent_id, int):
            raise web.HTTPBadRequest(text="A direction must be selected for a subject")
    else:
        raise web.HTTPBadRequest(text="Only directions and subjects are editable here")

    async with async_session() as session:
        if parent_id is not None:
            parent = await session.get(Category, parent_id)
            if parent is None or parent.category_type != CategoryType.DIRECTION:
                raise web.HTTPBadRequest(text="Selected direction does not exist")

        base_slug = title.lower()
        import re

        base_slug = re.sub(r"[^a-z0-9\s_-]", "", base_slug)
        base_slug = re.sub(r"[\s_]+", "_", base_slug).strip("_")[:50] or "category"
        slug = base_slug
        suffix = 1
        while await session.scalar(select(Category.id).where(Category.slug == slug)):
            slug = f"{base_slug[:44]}_{suffix}"
            suffix += 1

        category = Category(
            slug=slug,
            category_type=category_type,
            parent_id=parent_id,
        )
        session.add(category)
        await session.flush()
        translation = CategoryTranslation(
            category_id=category.id,
            language_code="uz_latn",
            name=title,
        )
        session.add(translation)
        await session.commit()
        return web.json_response(serialize_category(category, [translation]), status=201)


async def update_category(request: web.Request) -> web.Response:
    category_id = int(request.match_info["category_id"])
    payload = await read_json(request)
    async with async_session() as session:
        category = await session.get(Category, category_id)
        if category is None:
            raise web.HTTPNotFound(text="Category not found")
        if "parent_id" in payload:
            parent_id = payload["parent_id"]
            if category.category_type == CategoryType.DIRECTION:
                raise web.HTTPBadRequest(text="Directions cannot have a parent")
            parent = await session.get(Category, parent_id) if isinstance(parent_id, int) else None
            if parent is None or parent.category_type != CategoryType.DIRECTION:
                raise web.HTTPBadRequest(text="Selected direction does not exist")
            category.parent_id = parent.id

        if "name" in payload:
            title = clean_text(payload, "name", required=True)
            translation = await session.scalar(
                select(CategoryTranslation).where(
                    CategoryTranslation.category_id == category_id,
                    CategoryTranslation.language_code == "uz_latn",
                )
            )
            if translation is None:
                session.add(CategoryTranslation(
                    category_id=category_id,
                    language_code="uz_latn",
                    name=title,
                ))
            else:
                translation.name = title

        await session.commit()
        translations = (
            await session.execute(
                select(CategoryTranslation).where(
                    CategoryTranslation.category_id == category_id
                )
            )
        ).scalars().all()
        return web.json_response(serialize_category(category, translations))


async def delete_category(request: web.Request) -> web.Response:
    category_id = int(request.match_info["category_id"])
    async with async_session() as session:
        category = await session.get(Category, category_id)
        if category is None:
            raise web.HTTPNotFound(text="Category not found")
        has_children = await session.scalar(
            select(Category.id).where(Category.parent_id == category_id).limit(1)
        )
        has_books = await session.scalar(
            select(Book.id).where(Book.category_id == category_id).limit(1)
        )
        if has_children or has_books:
            raise web.HTTPConflict(
                text="This category has subjects or books; move/delete them first"
            )
        await session.delete(category)
        await session.commit()
    return web.json_response({"ok": True})


async def list_books(_request: web.Request) -> web.Response:
    async with async_session() as session:
        rows = (
            await session.execute(
                select(BookTranslation, Book, Category)
                .join(Book, Book.id == BookTranslation.book_id)
                .join(Category, Category.id == Book.category_id)
                .order_by(BookTranslation.id.desc())
            )
        ).all()
    return web.json_response([
        serialize_book(book, translation, category)
        for translation, book, category in rows
    ])


async def create_book(request: web.Request) -> web.Response:
    payload = await read_json(request)
    title = clean_text(payload, "title", required=True)
    author = clean_text(payload, "author")
    language = clean_text(payload, "language_code", required=True)
    if language not in config.SUPPORTED_LANGUAGES:
        raise web.HTTPBadRequest(text="Unsupported language")
    category_id = payload.get("category_id")
    if not isinstance(category_id, int):
        raise web.HTTPBadRequest(text="Select a subject")
    resource_url = clean_text(payload, "resource_url")
    file_id = clean_text(payload, "file_id")
    if bool(resource_url) == bool(file_id):
        raise web.HTTPBadRequest(text="Provide exactly one file or URL")
    if resource_url and urlsplit(resource_url).scheme not in {"http", "https"}:
        raise web.HTTPBadRequest(text="Resource URL must use HTTP or HTTPS")

    async with async_session() as session:
        category = await session.get(Category, category_id)
        if category is None or category.category_type != CategoryType.SUBJECT:
            raise web.HTTPBadRequest(text="Selected subject does not exist")
        book = Book(category_id=category_id, original_language=language)
        session.add(book)
        await session.flush()
        translation = BookTranslation(
            book_id=book.id,
            language_code=language,
            title=title,
            author=author,
            file_id=file_id,
            channel_post_url=resource_url,
        )
        session.add(translation)
        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()
            raise web.HTTPConflict(text="This book already has a translation in this language") from None
        return web.json_response(serialize_book(book, translation, category), status=201)


async def update_book(request: web.Request) -> web.Response:
    translation_id = int(request.match_info["translation_id"])
    payload = await read_json(request)
    async with async_session() as session:
        translation = await session.get(BookTranslation, translation_id)
        if translation is None:
            raise web.HTTPNotFound(text="Book not found")
        book = await session.get(Book, translation.book_id)
        if book is None:
            raise web.HTTPNotFound(text="Book record not found")

        if "title" in payload:
            translation.title = clean_text(payload, "title", required=True)
        if "author" in payload:
            translation.author = clean_text(payload, "author")
        if "language_code" in payload:
            language = clean_text(payload, "language_code", required=True)
            if language not in config.SUPPORTED_LANGUAGES:
                raise web.HTTPBadRequest(text="Unsupported language")
            translation.language_code = language
            book.original_language = language
        if "category_id" in payload:
            category_id = payload["category_id"]
            category = await session.get(Category, category_id) if isinstance(category_id, int) else None
            if category is None or category.category_type != CategoryType.SUBJECT:
                raise web.HTTPBadRequest(text="Selected subject does not exist")
            book.category_id = category_id
        if "resource_url" in payload:
            resource_url = clean_text(payload, "resource_url")
            if resource_url and urlsplit(resource_url).scheme not in {"http", "https"}:
                raise web.HTTPBadRequest(text="Resource URL must use HTTP or HTTPS")
            translation.file_id = None
            translation.channel_post_url = resource_url
        if "file_id" in payload:
            file_id = clean_text(payload, "file_id", required=True)
            translation.file_id = file_id
            translation.channel_post_url = None

        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()
            raise web.HTTPConflict(text="This book already has a translation in this language") from None
        category = await session.get(Category, book.category_id)
        return web.json_response(serialize_book(book, translation, category))


async def delete_book(request: web.Request) -> web.Response:
    translation_id = int(request.match_info["translation_id"])
    async with async_session() as session:
        translation = await session.get(BookTranslation, translation_id)
        if translation is None:
            raise web.HTTPNotFound(text="Book not found")
        book_id = translation.book_id
        await session.delete(translation)
        await session.flush()
        remaining = await session.scalar(
            select(func.count()).select_from(BookTranslation).where(
                BookTranslation.book_id == book_id
            )
        )
        if not remaining:
            book = await session.get(Book, book_id)
            if book:
                await session.delete(book)
        await session.commit()
    return web.json_response({"ok": True})


async def upload_book_file(request: web.Request) -> web.Response:
    reader = await request.multipart()
    field = await reader.next()
    if field is None or field.name != "file" or not field.filename:
        raise web.HTTPBadRequest(text="Select a document to upload")
    chunks: list[bytes] = []
    size = 0
    while chunk := await field.read_chunk():
        size += len(chunk)
        if size > 20 * 1024 * 1024:
            raise web.HTTPRequestEntityTooLarge(
                max_size=20 * 1024 * 1024,
                actual_size=size,
            )
        chunks.append(chunk)
    if not size:
        raise web.HTTPBadRequest(text="The selected file is empty")

    document = BufferedInputFile(b"".join(chunks), filename=Path(field.filename).name)
    sent = await request.app[BOT_KEY].send_document(
        chat_id=config.ADMIN_IDS[0],
        document=document,
    )
    if sent.document is None:
        raise web.HTTPBadGateway(text="Telegram did not return the uploaded file")
    return web.json_response({
        "file_id": sent.document.file_id,
        "file_name": sent.document.file_name,
    })


async def list_programs(_request: web.Request) -> web.Response:
    async with async_session() as session:
        programs = (
            await session.execute(select(Program).order_by(Program.title))
        ).scalars().all()
    return web.json_response([serialize_program(item) for item in programs])


async def retry_classification(_request: web.Request) -> web.Response:
    processed = await classify_pending_resources(reclassify_uncategorized=True)
    async with async_session() as session:
        categorized = await session.scalar(
            select(func.count())
            .select_from(RawContent)
            .where(RawContent.subject_category != "Uncategorized")
        )
        uncategorized = await session.scalar(
            select(func.count())
            .select_from(RawContent)
            .where(RawContent.subject_category == "Uncategorized")
        )
    return web.json_response({
        "processed": processed,
        "categorized": categorized or 0,
        "uncategorized": uncategorized or 0,
    })


async def create_program(request: web.Request) -> web.Response:
    payload = await read_json(request)
    title = clean_text(payload, "title", required=True)
    description = clean_text(payload, "description")
    guide = clean_text(payload, "guide")
    raw_links = clean_text(payload, "links")
    subject_id = payload.get("subject_id")
    if subject_id is not None:
        raise web.HTTPBadRequest(
            text="Programs are independent and cannot be assigned to mechanics sections"
        )
    if raw_links:
        try:
            parse_program_links(raw_links)
        except ValueError as error:
            raise web.HTTPBadRequest(text=str(error)) from None
    async with async_session() as session:
        program = Program(
            title=title,
            subject_id=None,
            description=description,
            guide=guide,
            links=raw_links,
        )
        session.add(program)
        await session.commit()
        return web.json_response(serialize_program(program), status=201)


async def update_program(request: web.Request) -> web.Response:
    program_id = int(request.match_info["program_id"])
    payload = await read_json(request)
    async with async_session() as session:
        program = await session.get(Program, program_id)
        if program is None:
            raise web.HTTPNotFound(text="Program not found")
        for key in ("title", "description", "guide", "links"):
            if key in payload:
                value = clean_text(payload, key, required=(key == "title"))
                if key == "links" and value:
                    try:
                        parse_program_links(value)
                    except ValueError as error:
                        raise web.HTTPBadRequest(text=str(error)) from None
                setattr(program, key, value)
        if payload.get("subject_id") is not None:
            raise web.HTTPConflict(
                text="Programs are independent of mechanics sections"
            )
        program.subject_id = None
        await session.commit()
        return web.json_response(serialize_program(program))


async def delete_program(request: web.Request) -> web.Response:
    program_id = int(request.match_info["program_id"])
    async with async_session() as session:
        program = await session.get(Program, program_id)
        if program is None:
            raise web.HTTPNotFound(text="Program not found")
        await session.execute(
            CategorizedContent.__table__.update()
            .where(CategorizedContent.program_id == program_id)
            .values(program_id=None)
        )
        await session.delete(program)
        await session.commit()
    return web.json_response({"ok": True})


async def broadcast(request: web.Request) -> web.Response:
    payload = await read_json(request)
    text = clean_text(payload, "text", required=True)
    if len(text) > 4096:
        raise web.HTTPBadRequest(text="Telegram messages are limited to 4096 characters")
    async with async_session() as session:
        recipients = (
            await session.execute(
                select(User.telegram_id).where(User.telegram_id.not_in(config.ADMIN_IDS))
            )
        ).scalars().all()
    sent, failures = await send_broadcast(request.app[BOT_KEY], recipients, text)
    return web.json_response({
        "sent": sent,
        "total": len(recipients),
        "failures": failures,
    })


async def publish_book(request: web.Request) -> web.Response:
    translation_id = int(request.match_info["translation_id"])
    async with async_session() as session:
        translation = await session.get(BookTranslation, translation_id)
        if translation is None:
            raise web.HTTPNotFound(text="Book not found")
        book = await session.get(Book, translation.book_id)
        category = await session.get(Category, book.category_id) if book else None
        caption = build_channel_post_caption(
            translation.title,
            category.slug if category else "-",
            translation.author,
        )
        bot = request.app[BOT_KEY]
        markup = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(
                text="🤖 Botda ko'rish",
                url=f"https://t.me/{config.BOT_USERNAME}?start=material_{translation.id}",
            )]
        ]) if config.BOT_USERNAME else None
        if translation.file_id:
            sent = await bot.send_document(
                chat_id=config.CHANNEL_ID,
                document=translation.file_id,
                caption=caption,
                reply_markup=markup,
            )
        elif translation.channel_post_url:
            sent = await bot.send_message(
                chat_id=config.CHANNEL_ID,
                text=f"{caption}\n\n🔗 {escape(translation.channel_post_url)}",
                reply_markup=markup,
            )
        else:
            raise web.HTTPConflict(text="This book has no file or URL to publish")

        translation.channel_post_url = (
            f"https://t.me/c/{abs(config.CHANNEL_ID)}/{sent.message_id}"
        )
        await session.commit()
    return web.json_response({"ok": True, "message_id": sent.message_id})


def create_app(access_token: str, bot: Bot) -> web.Application:
    app = web.Application(
        middlewares=[local_auth_middleware],
        client_max_size=21 * 1024 * 1024,
    )
    app[ACCESS_TOKEN_KEY] = access_token
    app[BOT_KEY] = bot
    app.router.add_get("/", index)
    app.router.add_get("/api/dashboard", dashboard)
    app.router.add_get("/api/users", list_users)
    app.router.add_get("/api/catalog/options", catalog_options)
    app.router.add_post("/api/catalog/directions", create_direction)
    app.router.add_post("/api/catalog/subjects", create_subject)
    app.router.add_get("/api/raw-content", list_raw_contents)
    app.router.add_patch("/api/raw-content/{raw_content_id}", update_raw_content)
    app.router.add_delete("/api/raw-content/{raw_content_id}", delete_raw_content)
    app.router.add_get("/api/categories", list_categories)
    app.router.add_post("/api/categories", create_category)
    app.router.add_patch("/api/categories/{category_id}", update_category)
    app.router.add_delete("/api/categories/{category_id}", delete_category)
    app.router.add_get("/api/books", list_books)
    app.router.add_post("/api/books", create_book)
    app.router.add_patch("/api/books/{translation_id}", update_book)
    app.router.add_delete("/api/books/{translation_id}", delete_book)
    app.router.add_post("/api/books/upload", upload_book_file)
    app.router.add_post("/api/books/{translation_id}/publish", publish_book)
    app.router.add_get("/api/programs", list_programs)
    app.router.add_post("/api/classification/retry", retry_classification)
    app.router.add_post("/api/programs", create_program)
    app.router.add_patch("/api/programs/{program_id}", update_program)
    app.router.add_delete("/api/programs/{program_id}", delete_program)
    app.router.add_post("/api/broadcast", broadcast)
    return app


async def start_local_admin(bot: Bot) -> web.AppRunner:
    if not config.ADMIN_IDS:
        raise RuntimeError("ADMIN_IDS bo'sh. Lokal web admin uchun kamida bitta admin ID kerak.")
    if not config.LOCAL_ADMIN_PASSWORD:
        raise RuntimeError(
            "LOCAL_ADMIN_PASSWORD bo'sh. Lokal admin uchun .env faylida parol belgilang."
        )

    app = create_app(config.LOCAL_ADMIN_PASSWORD, bot)

    runner = web.AppRunner(app, access_log=None)
    try:
        await runner.setup()
        site = web.TCPSite(
            runner,
            host=config.LOCAL_ADMIN_HOST,
            port=config.LOCAL_ADMIN_PORT,
        )
        await site.start()
    except BaseException:
        await runner.cleanup()
        raise

    print("Local admin dashboard: http://127.0.0.1:8765")
    print("Use LOCAL_ADMIN_PASSWORD from .env for dashboard access.")
    print("Listening only on this computer (127.0.0.1). Press Ctrl+C to stop.")
    return runner


async def main() -> None:
    if not config.BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN bo'sh. .env faylini tekshiring.")

    await init_db()
    bot = Bot(token=config.BOT_TOKEN)
    runner = await start_local_admin(bot)

    try:
        await asyncio.Event().wait()
    finally:
        await runner.cleanup()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
