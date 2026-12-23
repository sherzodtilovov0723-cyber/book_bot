from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from sqlalchemy import func, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.engine import make_url

from database.literature import LiteratureBase, LiteratureItem

logger = logging.getLogger(__name__)
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_INPUT = PROJECT_ROOT / "JSONLAR" / "library.json"
SUPPORTED_KEYWORD_LANGUAGES = {"uz", "ru", "eng"}
SOURCE_LANGUAGE_MAP = {
    "uz": "uz",
    "uz_latn": "uz",
    "uz_lotin": "uz",
    "ru": "ru",
    "en": "eng",
    "eng": "eng",
    "other": "other",
}


def _required_text(record: Mapping[str, Any], field: str) -> str:
    value = record.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Record field {field!r} must be a non-empty string")
    return value.strip()


def _text_array(value: Any, field: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or any(
        not isinstance(item, str) for item in value
    ):
        raise ValueError(f"Record field {field!r} must be an array of strings")
    return list(dict.fromkeys(item.strip() for item in value if item.strip()))


def _optional_integer(value: Any, field: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"Record field {field!r} must be an integer or null")
    return value


def _optional_rating(value: Any) -> int | None:
    result = _optional_integer(value, "rating")
    if result is not None and not 1 <= result <= 5:
        raise ValueError("Record field 'rating' must be between 1 and 5")
    return result


def _optional_confidence(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("Record field 'confidence' must be numeric or null")
    result = float(value)
    if not 0 <= result <= 1:
        raise ValueError("Record field 'confidence' must be between 0 and 1")
    return result


def _normalize_keywords(value: Any) -> dict[str, list[str]]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise ValueError("Record field 'keywords' must be an object or null")
    result: dict[str, list[str]] = {}
    for source_key, tags in value.items():
        normalized_key = {"en": "eng"}.get(source_key, source_key)
        if normalized_key not in SUPPORTED_KEYWORD_LANGUAGES:
            continue
        normalized_tags = _text_array(tags, f"keywords.{source_key}")
        result[normalized_key] = list(
            dict.fromkeys(result.get(normalized_key, []) + normalized_tags)
        )
    return result


def normalize_record(record: Any, position: int) -> dict[str, Any]:
    """Validate one JSON entry and map source language aliases to uz/eng/ru."""
    if not isinstance(record, Mapping):
        raise ValueError(f"JSON entry {position} must be an object")

    msg_id = _optional_integer(record.get("msg_id"), "msg_id")
    if msg_id is None or msg_id <= 0:
        raise ValueError(f"JSON entry {position} must have a positive msg_id")
    language_value = record.get("language")
    language = SOURCE_LANGUAGE_MAP.get(language_value) if isinstance(
        language_value, str
    ) else None
    if language is None:
        raise ValueError(
            f"JSON entry {position} has unsupported language {language_value!r}"
        )

    authors = _text_array(record.get("authors"), "authors")
    domains = _text_array(record.get("domain"), "domain")
    topics = _text_array(record.get("topics"), "topics")
    year = _optional_integer(record.get("year"), "year")
    pages = _optional_integer(record.get("pages"), "pages")
    if year is not None and not 1000 <= year <= 3000:
        raise ValueError(f"JSON entry {position} has an invalid year")
    if pages is not None and pages <= 0:
        raise ValueError(f"JSON entry {position} has invalid pages")

    is_book = record.get("is_book", True)
    if not isinstance(is_book, bool):
        raise ValueError(f"JSON entry {position} field 'is_book' must be boolean")

    return {
        "msg_id": msg_id,
        "link": _required_text(record, "link"),
        "title": _required_text(record, "title"),
        "authors": authors,
        "year": year,
        "language": language,
        "pages": pages,
        "domain": domains,
        "kind": record.get("kind") if isinstance(record.get("kind"), str) else None,
        "level": record.get("level") if isinstance(record.get("level"), str) else None,
        "is_book": is_book,
        "topics": topics,
        "keywords": _normalize_keywords(record.get("keywords")),
        "description_uz": (
            record.get("description_uz")
            if isinstance(record.get("description_uz"), str)
            else None
        ),
        "rating": _optional_rating(record.get("rating")),
        "confidence": _optional_confidence(record.get("confidence")),
    }


def load_records(input_path: Path) -> list[dict[str, Any]]:
    """Load and validate a JSON array, rejecting duplicate identifiers."""
    with input_path.open("r", encoding="utf-8") as file:
        payload = json.load(file)
    if not isinstance(payload, list):
        raise ValueError("Input JSON root must be an array of literature objects")

    records = [normalize_record(row, index) for index, row in enumerate(payload)]
    msg_ids = [row["msg_id"] for row in records]
    links = [row["link"] for row in records]
    if len(set(msg_ids)) != len(msg_ids):
        raise ValueError("Input JSON contains duplicate msg_id values")
    if len(set(links)) != len(links):
        raise ValueError("Input JSON contains duplicate link values")
    return records


def _database_url() -> str:
    url = os.environ.get("LITERATURE_DATABASE_URL") or os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError(
            "Set LITERATURE_DATABASE_URL or DATABASE_URL to a PostgreSQL async URL"
        )
    parsed = make_url(url)
    if parsed.get_backend_name() != "postgresql":
        raise RuntimeError(
            "Literature seeding requires PostgreSQL; configure a postgresql+asyncpg URL"
        )
    if parsed.drivername == "postgresql":
        url = parsed.set(drivername="postgresql+asyncpg").render_as_string(
            hide_password=False
        )
    elif parsed.drivername != "postgresql+asyncpg":
        raise RuntimeError("Use the asyncpg driver in the PostgreSQL database URL")
    return url


async def seed_records(
    records: Iterable[Mapping[str, Any]],
    *,
    batch_size: int = 500,
    create_schema: bool = False,
) -> int:
    """Upsert records in batches within one transaction."""
    if batch_size < 1:
        raise ValueError("batch_size must be greater than zero")

    rows = list(records)
    engine = create_async_engine(_database_url(), pool_pre_ping=True)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            if create_schema:
                await connection.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
                await connection.run_sync(LiteratureBase.metadata.create_all)

        async with factory() as session:
            async with session.begin():
                for start in range(0, len(rows), batch_size):
                    batch = rows[start : start + batch_size]
                    statement = insert(LiteratureItem).values(batch)
                    excluded = statement.excluded
                    updates = {
                        column.name: getattr(excluded, column.name)
                        for column in LiteratureItem.__table__.columns
                        if column.name not in {
                            "id",
                            "msg_id",
                            "created_at",
                            "updated_at",
                            "search_text",
                            "search_vector",
                        }
                    }
                    updates["updated_at"] = func.now()
                    await session.execute(
                        statement.on_conflict_do_update(
                            constraint="uq_literature_items_msg_id",
                            set_=updates,
                        )
                    )
                    logger.info(
                        "Upserted literature batch %d-%d of %d",
                        start + 1,
                        start + len(batch),
                        len(rows),
                    )
        return len(rows)
    finally:
        await engine.dispose()


async def _run(input_path: Path, batch_size: int, create_schema: bool) -> int:
    records = await asyncio.to_thread(load_records, input_path)
    return await seed_records(
        records,
        batch_size=batch_size,
        create_schema=create_schema,
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Validate and upsert literature JSON into PostgreSQL."
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=DEFAULT_INPUT,
        help="Path to the JSON array (default: JSONLAR/library.json)",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=500,
        help="Rows per upsert statement (default: 500)",
    )
    parser.add_argument(
        "--create-schema",
        action="store_true",
        help="Create the table/indexes before seeding (requires pg_trgm privileges).",
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        count = asyncio.run(_run(args.input, args.batch_size, args.create_schema))
    except (OSError, json.JSONDecodeError, ValueError, RuntimeError):
        logger.exception("Literature import failed")
        raise SystemExit(1) from None
    print(f"Upserted {count} literature records from {args.input}")


if __name__ == "__main__":
    main()
