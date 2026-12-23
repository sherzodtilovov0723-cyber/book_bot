from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    DateTime,
    Identity,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class LiteratureBase(DeclarativeBase):
    """Metadata for the separately managed PostgreSQL literature catalog."""


_SEARCH_TEXT_EXPRESSION = """
coalesce(title, '') || ' ' ||
coalesce(description_uz, '') || ' ' ||
coalesce(array_to_string(authors, ' '), '') || ' ' ||
coalesce(array_to_string(topics, ' '), '') || ' ' ||
coalesce(keywords::text, '')
"""
_SEARCH_VECTOR_EXPRESSION = f"to_tsvector('simple'::regconfig, {_SEARCH_TEXT_EXPRESSION})"


class LiteratureItem(LiteratureBase):
    """One source-dataset record, independent of Telegram book translations."""

    __tablename__ = "literature_items"
    __table_args__ = (
        UniqueConstraint("msg_id", name="uq_literature_items_msg_id"),
        UniqueConstraint("link", name="uq_literature_items_link"),
        CheckConstraint("msg_id > 0", name="ck_literature_items_msg_id_positive"),
        CheckConstraint("btrim(title) <> ''", name="ck_literature_items_title_nonempty"),
        CheckConstraint(
            "language IN ('uz', 'eng', 'ru', 'other')",
            name="ck_literature_items_language",
        ),
        CheckConstraint(
            "year IS NULL OR year BETWEEN 1000 AND 3000",
            name="ck_literature_items_year",
        ),
        CheckConstraint(
            "pages IS NULL OR pages > 0",
            name="ck_literature_items_pages",
        ),
        CheckConstraint(
            "rating IS NULL OR rating BETWEEN 1 AND 5",
            name="ck_literature_items_rating",
        ),
        CheckConstraint(
            "confidence IS NULL OR confidence BETWEEN 0 AND 1",
            name="ck_literature_items_confidence",
        ),
        CheckConstraint(
            "jsonb_typeof(keywords) = 'object'",
            name="ck_literature_items_keywords_object",
        ),
        Index("ix_literature_items_language_level_kind", "language", "level", "kind"),
        Index("ix_literature_items_year", "year"),
        Index("ix_literature_items_rating", text("rating DESC")),
        Index("ix_literature_items_domain_gin", "domain", postgresql_using="gin"),
        Index("ix_literature_items_topics_gin", "topics", postgresql_using="gin"),
        Index(
            "ix_literature_items_keywords_gin",
            "keywords",
            postgresql_using="gin",
            postgresql_ops={"keywords": "jsonb_path_ops"},
        ),
        Index(
            "ix_literature_items_search_vector_gin",
            "search_vector",
            postgresql_using="gin",
        ),
        Index(
            "ix_literature_items_search_text_trgm",
            func.lower(text("search_text")).label("search_text_lower"),
            postgresql_using="gin",
            postgresql_ops={"search_text_lower": "gin_trgm_ops"},
        ),
        Index(
            "ix_literature_items_title_trgm",
            func.lower(text("title")).label("title_lower"),
            postgresql_using="gin",
            postgresql_ops={"title_lower": "gin_trgm_ops"},
        ),
    )

    id: Mapped[int] = mapped_column(
        BigInteger,
        Identity(always=False),
        primary_key=True,
    )
    msg_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    link: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    authors: Mapped[list[str]] = mapped_column(
        ARRAY(Text),
        nullable=False,
        server_default=text("'{}'::text[]"),
    )
    year: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    language: Mapped[str] = mapped_column(String(10), nullable=False)
    pages: Mapped[int | None] = mapped_column(Integer, nullable=True)
    domain: Mapped[list[str]] = mapped_column(
        ARRAY(Text),
        nullable=False,
        server_default=text("'{}'::text[]"),
    )
    kind: Mapped[str | None] = mapped_column(Text, nullable=True)
    level: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_book: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("TRUE"),
    )
    topics: Mapped[list[str]] = mapped_column(
        ARRAY(Text),
        nullable=False,
        server_default=text("'{}'::text[]"),
    )
    keywords: Mapped[dict[str, list[str]]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
    )
    description_uz: Mapped[str | None] = mapped_column(Text, nullable=True)
    rating: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(4, 3), nullable=True)
    search_text: Mapped[str] = mapped_column(
        Text,
        Computed(_SEARCH_TEXT_EXPRESSION, persisted=True),
    )
    search_vector: Mapped[str] = mapped_column(
        TSVECTOR,
        Computed(_SEARCH_VECTOR_EXPRESSION, persisted=True),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
