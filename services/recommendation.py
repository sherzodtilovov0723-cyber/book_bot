"""
Tavsiya (Recommendation) mantig'i.

Qadamlar:
1) Foydalanuvchi kategoriyaga kirganda -> uning tilidagi kitoblar qidiriladi.
2) Agar natija bo'sh bo'lsa -> shu kategoriyadagi BOSHQA tillardagi kitoblar
   yig'ilib, foydalanuvchiga "faqat X tilida mavjud" degan tavsiya bilan
   ko'rsatiladi (button orqali ham chaqirilishi mumkin).
3) Aniq bitta kitobni ochishda -> agar foydalanuvchi tilidagi versiya
   yo'q bo'lib qolsa (masalan link eskirgan/keyin o'chirilgan holat uchun
   himoya), muqobil tildagi versiyasi avtomatik taklif qilinadi.
"""

from dataclasses import dataclass

from database import requests as db
from database.models import BookTranslation


@dataclass
class CategoryBooksResult:
    primary: list[BookTranslation]          # foydalanuvchi tilidagi kitoblar
    has_primary: bool
    fallback_available: bool                # boshqa tillarda mavjudmi
    fallback_language_samples: set[str]      # qaysi tillarda mavjud (UI uchun)


async def resolve_category_books(category_id: int, user_language: str) -> CategoryBooksResult:
    primary = await db.get_books_by_category_and_language(category_id, user_language)

    if primary:
        return CategoryBooksResult(
            primary=primary,
            has_primary=True,
            fallback_available=False,
            fallback_language_samples=set(),
        )

    # 1-natija bo'sh -> tavsiya uchun boshqa tillarni tekshiramiz
    others = await db.get_books_in_other_languages(category_id, exclude_language=user_language)
    fallback_langs = {bt.language_code for bt in others}

    return CategoryBooksResult(
        primary=[],
        has_primary=False,
        fallback_available=bool(others),
        fallback_language_samples=fallback_langs,
    )


@dataclass
class BookResolution:
    translation: BookTranslation | None
    is_recommendation: bool  # True bo'lsa, bu foydalanuvchi tilida emas, muqobil taklif


async def resolve_single_book(book_translation_id: int, user_language: str) -> BookResolution:
    """
    Foydalanuvchi ro'yxatdan bitta kitobni tanlaganda chaqiriladi.
    Agar u allaqachon foydalanuvchi tilidagi versiya bo'lsa -> to'g'ridan-to'g'ri qaytadi.
    Aks holda (masalan "boshqa tillar" ro'yxatidan tanlangan bo'lsa) shunchaki
    o'sha versiyani qaytaradi, lekin `is_recommendation=True` deb belgilaydi,
    handler shunga qarab qo'shimcha ogohlantiruvchi matn ko'rsatadi.
    """
    translation = await db.get_book_translation(book_translation_id)
    if translation is None:
        return BookResolution(translation=None, is_recommendation=False)

    is_recommendation = translation.language_code != user_language
    return BookResolution(translation=translation, is_recommendation=is_recommendation)
