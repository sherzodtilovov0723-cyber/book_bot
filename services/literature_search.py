from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import bindparam, func, literal_column, or_, select, text
from sqlalchemy.dialects.postgresql import ARRAY, TEXT
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from database.literature import LiteratureItem


async def search_literature(
    session: AsyncSession,
    query: str,
    *,
    domains: Sequence[str] | None = None,
    level: str | None = None,
    language: str | None = None,
    kind: str | None = None,
    limit: int = 20,
    trigram_threshold: float = 0.25,
) -> list[LiteratureItem]:
    """Search multilingual text and apply optional array/facet filters."""
    normalized_query = query.strip()
    if not normalized_query:
        return []
    if not 1 <= limit <= 100:
        raise ValueError("limit must be between 1 and 100")
    if not 0 <= trigram_threshold <= 1:
        raise ValueError("trigram_threshold must be between 0 and 1")

    await session.execute(
        text("SELECT set_config('pg_trgm.similarity_threshold', :threshold, true)"),
        {"threshold": str(trigram_threshold)},
    )
    normalized = func.lower(LiteratureItem.search_text)
    needle = func.lower(bindparam("search_term"))
    fuzzy_match = normalized.bool_op("%")(needle)
    simple_config = literal_column("'simple'::regconfig")
    full_text_match = LiteratureItem.search_vector.bool_op("@@")(
        func.plainto_tsquery(simple_config, normalized_query)
    )

    filters: list[ColumnElement[bool]] = [or_(full_text_match, fuzzy_match)]
    if domains:
        filters.append(
            LiteratureItem.domain.overlap(
                bindparam("domains", value=list(domains), type_=ARRAY(TEXT))
            )
        )
    if level:
        filters.append(LiteratureItem.level == level)
    if language:
        normalized_language = {"uz_latn": "uz", "uz_lotin": "uz", "en": "eng"}.get(
            language,
            language,
        )
        if normalized_language not in {"uz", "eng", "ru", "other"}:
            raise ValueError(f"Unsupported literature language: {language}")
        filters.append(LiteratureItem.language == normalized_language)
    if kind:
        filters.append(LiteratureItem.kind == kind)

    rank = (
        func.ts_rank_cd(
            LiteratureItem.search_vector,
            func.plainto_tsquery(simple_config, normalized_query),
        )
        + func.similarity(normalized, needle)
    )
    statement = (
        select(LiteratureItem)
        .where(*filters)
        .order_by(rank.desc(), LiteratureItem.rating.desc().nulls_last())
        .limit(limit)
        .params(search_term=normalized_query)
    )
    if domains:
        statement = statement.params(domains=list(domains))
    result = await session.scalars(statement)
    return list(result)
