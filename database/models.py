import enum
from datetime import datetime

from sqlalchemy import (
    BigInteger, String, Integer, ForeignKey, DateTime, Enum, UniqueConstraint, func, Text,
    Float,
    JSON, Index, Boolean, false,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class CategoryType(str, enum.Enum):
    SUBJECT = "subject"       # Fanlar
    DIRECTION = "direction"   # Yo'nalishlar
    PROGRAM = "program"       # Dasturlar / boshqa


class MissingResourceStatus(str, enum.Enum):
    PENDING = "pending"
    ADDED = "added"
    IGNORED = "ignored"


# ---------------------------------------------------------------------------
# USERS
# ---------------------------------------------------------------------------
class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    telegram_id: Mapped[int] = mapped_column(BigInteger, unique=True, index=True)
    full_name: Mapped[str] = mapped_column(String(255), nullable=True)
    username: Mapped[str] = mapped_column(String(255), nullable=True)

    # uz_latn / ru / en
    language_code: Mapped[str] = mapped_column(String(10), default="uz_latn")

    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class MissingResourceRequest(Base):
    __tablename__ = "missing_resource_requests"
    __table_args__ = (
        Index("ix_missing_requests_status_created", "status", "created_at"),
        Index("ix_missing_requests_user_created", "user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # Telegram user ID; not a foreign key because users can search before /start.
    user_id: Mapped[int] = mapped_column(BigInteger)
    user_username: Mapped[str | None] = mapped_column(String(255), nullable=True)
    query_text: Mapped[str] = mapped_column(Text)
    status: Mapped[MissingResourceStatus] = mapped_column(
        Enum(
            MissingResourceStatus,
            name="missing_resource_status",
            values_callable=lambda values: [item.value for item in values],
            native_enum=False,
            create_constraint=True,
            validate_strings=True,
        ),
        default=MissingResourceStatus.PENDING,
        server_default=MissingResourceStatus.PENDING.value,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )
    claimed_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    claimed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )


# ---------------------------------------------------------------------------
# CATEGORIES  (o'z-o'ziga bog'liq daraxt: Fanlar > Yo'nalishlar > Dasturlar ...)
# ---------------------------------------------------------------------------
class Category(Base):
    __tablename__ = "categories"

    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(100), unique=True)
    category_type: Mapped[CategoryType] = mapped_column(Enum(CategoryType))
    parent_id: Mapped[int] = mapped_column(ForeignKey("categories.id"), nullable=True)

    children: Mapped[list["Category"]] = relationship(
        "Category", backref="parent", remote_side=[id]
    )
    translations: Mapped[list["CategoryTranslation"]] = relationship(
        back_populates="category", cascade="all, delete-orphan"
    )
    books: Mapped[list["Book"]] = relationship(back_populates="category")


class CategoryTranslation(Base):
    """Har bir kategoriya nomi 4 tilda alohida saqlanadi (i18n)."""
    __tablename__ = "category_translations"
    __table_args__ = (UniqueConstraint("category_id", "language_code"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    category_id: Mapped[int] = mapped_column(ForeignKey("categories.id"))
    language_code: Mapped[str] = mapped_column(String(10))
    name: Mapped[str] = mapped_column(String(255))

    category: Mapped["Category"] = relationship(back_populates="translations")


# ---------------------------------------------------------------------------
# BOOKS  (mavhum "kitob" — tilidan qat'iy nazar bitta asar)
# ---------------------------------------------------------------------------
class Book(Base):
    __tablename__ = "books"

    id: Mapped[int] = mapped_column(primary_key=True)
    category_id: Mapped[int] = mapped_column(ForeignKey("categories.id"))
    # Kitobning asl (original) tili — statistikadan tashqari amaliy ahamiyati yo'q
    original_language: Mapped[str] = mapped_column(String(10), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    category: Mapped["Category"] = relationship(back_populates="books")
    translations: Mapped[list["BookTranslation"]] = relationship(
        back_populates="book", cascade="all, delete-orphan"
    )


class BookTranslation(Base):
    """
    Bitta Book -> N ta BookTranslation (har bir til uchun alohida fayl/versiya).
    Filtrlash va tavsiya mantig'i aynan shu jadval ustida ishlaydi.
    """
    __tablename__ = "book_translations"
    __table_args__ = (UniqueConstraint("book_id", "language_code"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    book_id: Mapped[int] = mapped_column(ForeignKey("books.id"))
    language_code: Mapped[str] = mapped_column(String(10), index=True)

    title: Mapped[str] = mapped_column(String(500))
    author: Mapped[str] = mapped_column(String(255), nullable=True)

    # Kanal integratsiyasi: ikkalasidan kamida bittasi to'ldirilishi kerak
    file_id: Mapped[str] = mapped_column(String(255), nullable=True)
    channel_message_id: Mapped[int] = mapped_column(BigInteger, nullable=True)
    channel_post_url: Mapped[str] = mapped_column(String(500), nullable=True)
    source_raw_content_id: Mapped[int | None] = mapped_column(
        ForeignKey("raw_contents.id", ondelete="SET NULL"),
        unique=True,
        nullable=True,
    )

    book: Mapped["Book"] = relationship(back_populates="translations")


class LibraryBookMetadata(Base):
    __tablename__ = "library_book_metadata"
    __table_args__ = (
        UniqueConstraint("book_id", name="uq_library_book_metadata_book_id"),
        UniqueConstraint("msg_id", name="uq_library_book_metadata_msg_id"),
        UniqueConstraint("link", name="uq_library_book_metadata_link"),
        Index("ix_library_book_metadata_facets", "language", "level", "kind"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    book_id: Mapped[int] = mapped_column(
        ForeignKey("books.id", ondelete="CASCADE"),
        nullable=False,
    )
    msg_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    link: Mapped[str] = mapped_column(Text, nullable=False)
    authors: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    language: Mapped[str] = mapped_column(String(10), nullable=False)
    pages: Mapped[int | None] = mapped_column(Integer, nullable=True)
    domain: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    kind: Mapped[str | None] = mapped_column(String(100), nullable=True)
    level: Mapped[str | None] = mapped_column(String(100), nullable=True)
    is_book: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    topics: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    keywords: Mapped[dict[str, list[str]]] = mapped_column(
        JSON,
        nullable=False,
        default=dict,
    )
    description_uz: Mapped[str | None] = mapped_column(Text, nullable=True)
    rating: Mapped[int | None] = mapped_column(Integer, nullable=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    search_text: Mapped[str] = mapped_column(Text, nullable=False, default="")


class BookCategoryAssignment(Base):
    __tablename__ = "book_category_assignments"
    __table_args__ = (
        UniqueConstraint("book_id", "source_domain", name="uq_book_category_domain"),
        Index("ix_book_category_assignments_category", "category_id", "book_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    book_id: Mapped[int] = mapped_column(
        ForeignKey("books.id", ondelete="CASCADE"),
        nullable=False,
    )
    category_id: Mapped[int] = mapped_column(
        ForeignKey("categories.id", ondelete="CASCADE"),
        nullable=False,
    )
    source_domain: Mapped[str] = mapped_column(String(100), nullable=False)


class Program(Base):
    __tablename__ = "programs"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(255))
    subject_id: Mapped[int | None] = mapped_column(
        ForeignKey("subjects.id", ondelete="SET NULL"), nullable=True, index=True
    )
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    guide: Mapped[str | None] = mapped_column(Text, nullable=True)
    links: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    subject: Mapped["Subject | None"] = relationship(back_populates="programs")
    categorized_contents: Mapped[list["CategorizedContent"]] = relationship(
        back_populates="program"
    )


class Channel(Base):
    __tablename__ = "channels"

    id: Mapped[int] = mapped_column(primary_key=True)
    telegram_chat_id: Mapped[int] = mapped_column(BigInteger, unique=True, index=True)
    title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    username: Mapped[str | None] = mapped_column(String(255), nullable=True)
    has_protected_content: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false()
    )
    last_message_id: Mapped[int] = mapped_column(BigInteger, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    raw_contents: Mapped[list["RawContent"]] = relationship(
        back_populates="channel", cascade="all, delete-orphan"
    )


class RawContent(Base):
    __tablename__ = "raw_contents"
    __table_args__ = (
        UniqueConstraint("channel_id", "message_id", name="uq_raw_channel_message"),
        Index("ix_raw_contents_status_message", "status", "message_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    channel_id: Mapped[int] = mapped_column(
        ForeignKey("channels.id", ondelete="CASCADE"), index=True
    )
    message_id: Mapped[int] = mapped_column(BigInteger)
    message_date: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    title: Mapped[str | None] = mapped_column(String(500), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    text: Mapped[str] = mapped_column(Text, default="")
    extracted_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    media_type: Mapped[str | None] = mapped_column(String(30), nullable=True)
    # Bot API file IDs are available on updates observed by this bot.
    file_id: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    file_unique_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    links: Mapped[list[str]] = mapped_column(JSON, default=list)
    link_contexts: Mapped[list[dict[str, str]]] = mapped_column(JSON, default=list)
    media_metadata: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="uncategorized", index=True)
    language_code: Mapped[str] = mapped_column(
        String(10), default="unknown", server_default="unknown"
    )
    subject_category: Mapped[str] = mapped_column(
        String(100), default="Uncategorized", server_default="Uncategorized"
    )
    is_classified: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false(), index=True
    )
    channel: Mapped["Channel"] = relationship(back_populates="raw_contents")
    categorization: Mapped["CategorizedContent | None"] = relationship(
        back_populates="raw_content", cascade="all, delete-orphan", uselist=False
    )


class Direction(Base):
    __tablename__ = "directions"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(255), unique=True)
    subjects: Mapped[list["Subject"]] = relationship(
        back_populates="direction", cascade="all, delete-orphan"
    )
    categorized_contents: Mapped[list["CategorizedContent"]] = relationship(
        back_populates="direction"
    )


class Subject(Base):
    __tablename__ = "subjects"
    __table_args__ = (
        UniqueConstraint("direction_id", "title", name="uq_subject_direction_title"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    direction_id: Mapped[int] = mapped_column(
        ForeignKey("directions.id", ondelete="CASCADE"), index=True
    )
    title: Mapped[str] = mapped_column(String(255))
    direction: Mapped["Direction"] = relationship(back_populates="subjects")
    programs: Mapped[list["Program"]] = relationship(back_populates="subject")
    categorized_contents: Mapped[list["CategorizedContent"]] = relationship(
        back_populates="subject"
    )


class CategorizedContent(Base):
    __tablename__ = "categorized_contents"

    id: Mapped[int] = mapped_column(primary_key=True)
    raw_content_id: Mapped[int] = mapped_column(
        ForeignKey("raw_contents.id", ondelete="CASCADE"), unique=True, index=True
    )
    direction_id: Mapped[int] = mapped_column(
        ForeignKey("directions.id", ondelete="RESTRICT"), index=True
    )
    subject_id: Mapped[int] = mapped_column(
        ForeignKey("subjects.id", ondelete="RESTRICT"), index=True
    )
    program_id: Mapped[int | None] = mapped_column(
        ForeignKey("programs.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    language_code: Mapped[str] = mapped_column(
        String(10), default="uz_latn", server_default="uz_latn"
    )
    categorized_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now()
    )
    raw_content: Mapped["RawContent"] = relationship(back_populates="categorization")
    direction: Mapped["Direction"] = relationship(back_populates="categorized_contents")
    subject: Mapped["Subject"] = relationship(back_populates="categorized_contents")
    program: Mapped["Program | None"] = relationship(back_populates="categorized_contents")
