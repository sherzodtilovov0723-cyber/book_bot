from sqlalchemy import or_, select

from database.engine import async_session
from database.models import (
    User,
    Category,
    CategoryTranslation,
    Book,
    BookTranslation,
    BookCategoryAssignment,
    LibraryBookMetadata,
    Program,
)


# ---------------------------------------------------------------------------
# USERS
# ---------------------------------------------------------------------------
async def get_or_create_user(telegram_id: int, full_name: str, username: str | None) -> User:
    async with async_session() as session:
        result = await session.execute(select(User).where(User.telegram_id == telegram_id))
        user = result.scalar_one_or_none()
        if user:
            return user

        user = User(telegram_id=telegram_id, full_name=full_name, username=username)
        session.add(user)
        await session.commit()
        await session.refresh(user)
        return user


async def set_user_language(telegram_id: int, language_code: str) -> None:
    async with async_session() as session:
        result = await session.execute(select(User).where(User.telegram_id == telegram_id))
        user = result.scalar_one_or_none()
        if user:
            user.language_code = language_code
            await session.commit()


async def get_user_language(telegram_id: int) -> str | None:
    async with async_session() as session:
        result = await session.execute(select(User).where(User.telegram_id == telegram_id))
        user = result.scalar_one_or_none()
        return user.language_code if user else None


async def get_programs() -> list[Program]:
    async with async_session() as session:
        result = await session.execute(select(Program).order_by(Program.title))
        return result.scalars().all()


# ---------------------------------------------------------------------------
# CATEGORIES
# ---------------------------------------------------------------------------
async def get_root_categories(category_type=None):
    """parent_id IS NULL bo'lgan asosiy bo'limlar (masalan, barcha 'Fanlar')."""
    async with async_session() as session:
        query = select(Category).where(Category.parent_id.is_(None))
        if category_type:
            query = query.where(Category.category_type == category_type)
        result = await session.execute(query)
        return result.scalars().all()


async def get_subcategories(parent_id: int):
    async with async_session() as session:
        result = await session.execute(select(Category).where(Category.parent_id == parent_id))
        return result.scalars().all()


async def get_category(category_id: int) -> Category | None:
    async with async_session() as session:
        return await session.get(Category, category_id)


async def get_category_name(category_id: int, language_code: str) -> str:
    async with async_session() as session:
        result = await session.execute(
            select(CategoryTranslation).where(
                CategoryTranslation.category_id == category_id,
                CategoryTranslation.language_code == language_code,
            )
        )
        translation = result.scalar_one_or_none(        )
        if translation:
            return translation.name
        # Fallback: agar tarjima topilmasa, birinchi mavjud nomni qaytaramiz
        fallback = await session.execute(
            select(CategoryTranslation).where(CategoryTranslation.category_id == category_id)
        )
        row = fallback.scalar_one_or_none()
        return row.name if row else "—"


async def search_catalog(
    query: str,
    language_code: str,
    limit: int = 20,
) -> tuple[list[tuple[Category, str]], list[BookTranslation]]:
    """Search all category names/slugs and book titles/authors, ignoring case."""
    normalized_query = query.strip().casefold()
    if not normalized_query:
        return [], []

    async with async_session() as session:
        category_rows = await session.execute(
            select(
                Category,
                CategoryTranslation.name,
                CategoryTranslation.language_code,
            )
            .outerjoin(CategoryTranslation, CategoryTranslation.category_id == Category.id)
            .order_by(Category.id)
        )
        categories_by_id: dict[int, tuple[Category, dict[str, str]]] = {}
        for category, name, translation_language in category_rows:
            if category.id not in categories_by_id:
                categories_by_id[category.id] = (category, {})
            if name and translation_language:
                categories_by_id[category.id][1][translation_language] = name

        matching_categories: list[tuple[Category, str]] = []
        for category, translations in categories_by_id.values():
            names = list(translations.values())
            if normalized_query in category.slug.casefold() or any(
                normalized_query in name.casefold() for name in names
            ):
                display_name = translations.get(language_code) or next(
                    iter(translations.values()), category.slug
                )
                matching_categories.append((category, display_name))
                if len(matching_categories) >= limit:
                    break

        library_matches = await session.scalars(
            select(BookTranslation)
            .join(
                LibraryBookMetadata,
                LibraryBookMetadata.book_id == BookTranslation.book_id,
            )
            .where(
                LibraryBookMetadata.search_text.contains(
                    normalized_query,
                    autoescape=True,
                )
            )
            .order_by(BookTranslation.id.desc())
            .limit(limit)
        )
        matching_books = list(library_matches)
        if len(matching_books) < limit:
            legacy_rows = await session.scalars(
                select(BookTranslation)
                .outerjoin(
                    LibraryBookMetadata,
                    LibraryBookMetadata.book_id == BookTranslation.book_id,
                )
                .where(LibraryBookMetadata.id.is_(None))
                .order_by(BookTranslation.id.desc())
            )
            for book in legacy_rows:
                if (
                    normalized_query in book.title.casefold()
                    or normalized_query in (book.author or "").casefold()
                ):
                    matching_books.append(book)
                    if len(matching_books) >= limit:
                        break

    return matching_categories, matching_books


# ---------------------------------------------------------------------------
# BOOKS + TAVSIYA MANTIG'I (RECOMMENDATION)
# ---------------------------------------------------------------------------
async def get_books_by_category_and_language(category_id: int, language_code: str):
    """1-qadam: foydalanuvchi tanlagan tildagi kitoblar (asosiy natija)."""
    async with async_session() as session:
        query = (
            select(BookTranslation)
            .join(Book, Book.id == BookTranslation.book_id)
            .where(
                or_(
                    Book.category_id == category_id,
                    Book.id.in_(
                        select(BookCategoryAssignment.book_id).where(
                            BookCategoryAssignment.category_id == category_id
                        )
                    ),
                )
            )
        )
        result = await session.execute(
            query.where(BookTranslation.language_code == language_code)
        )
        return result.scalars().all()


async def get_books_in_other_languages(category_id: int, exclude_language: str):
    """
    2-qadam (tavsiya): agar 1-qadam bo'sh bo'lsa yoki foydalanuvchi
    "boshqa tillar" tugmasini bossa — shu bo'limdagi qolgan barcha tillar.
    """
    async with async_session() as session:
        query = (
            select(BookTranslation)
            .join(Book, Book.id == BookTranslation.book_id)
            .where(
                or_(
                    Book.category_id == category_id,
                    Book.id.in_(
                        select(BookCategoryAssignment.book_id).where(
                            BookCategoryAssignment.category_id == category_id
                        )
                    ),
                )
            )
        )
        query = query.where(BookTranslation.language_code != exclude_language)
        result = await session.execute(query)
        return result.scalars().all()


async def find_alternative_translation(book_id: int, preferred_language: str) -> BookTranslation | None:
    """
    Aniq bitta kitob bo'yicha: agar `preferred_language`da versiya bo'lmasa,
    boshqa istalgan tildagi mavjud versiyasini qaytaradi (tavsiya sifatida).
    """
    async with async_session() as session:
        result = await session.execute(
            select(BookTranslation).where(
                BookTranslation.book_id == book_id,
                BookTranslation.language_code != preferred_language,
            )
        )
        return result.scalars().first()


async def get_book_translation(book_translation_id: int) -> BookTranslation | None:
    async with async_session() as session:
        result = await session.execute(
            select(BookTranslation).where(BookTranslation.id == book_translation_id)
        )
        return result.scalar_one_or_none()
