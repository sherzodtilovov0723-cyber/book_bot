from aiogram import F, Router
from aiogram.types import CallbackQuery

from config import config
from database import requests as db
from database.models import CategoryType
from keyboards.callback_data import (
    CategoryCallback,
    OtherLanguagesCallback,
    BookCallback,
    NavCallback,
)
from keyboards.inline import books_keyboard, categories_keyboard
from states.states import NavigationStates

router = Router(name="books")


@router.callback_query(NavCallback.filter(F.action == "back_category"))
async def back_category(
    callback: CallbackQuery,
    callback_data: NavCallback,
    _,
    lang: str,
    state,
) -> None:
    if callback_data.category_id == 0:
        categories = await db.get_root_categories(category_type=CategoryType.DIRECTION)
        names = {
            category.id: await db.get_category_name(category.id, lang)
            for category in categories
        }
        await state.set_state(NavigationStates.browsing_category)
        await callback.message.edit_text(
            _("main_menu"),
            reply_markup=categories_keyboard(categories, names, _),
        )
        await callback.answer()
        return

    subcategories = await db.get_subcategories(callback_data.category_id)
    if subcategories:
        names = {
            category.id: await db.get_category_name(category.id, lang)
            for category in subcategories
        }
        category_name = await db.get_category_name(callback_data.category_id, lang)
        await callback.message.edit_text(
            _("subjects_in_direction", direction=category_name),
            reply_markup=categories_keyboard(
                subcategories,
                names,
                _,
                back_category_id=0,
            ),
        )
        await callback.answer()
        return

    from services.recommendation import resolve_category_books

    result = await resolve_category_books(callback_data.category_id, lang)
    category_name = await db.get_category_name(callback_data.category_id, lang)
    category = await db.get_category(callback_data.category_id)
    back_category_id = category.parent_id if category is not None else None

    if result.has_primary:
        text = _("books_in_category", category=category_name, language=config.SUPPORTED_LANGUAGES[lang])
        markup = books_keyboard(
            result.primary,
            _,
            category_id=callback_data.category_id,
            show_other_languages_button=True,
            language_code=lang,
            back_category_id=back_category_id,
        )
    elif result.fallback_available:
        text = _("no_books_in_language", language=config.SUPPORTED_LANGUAGES[lang])
        markup = books_keyboard(
            [],
            _,
            category_id=callback_data.category_id,
            show_other_languages_button=True,
            language_code=lang,
            back_category_id=back_category_id,
        )
    else:
        text = _("no_books_in_language", language=config.SUPPORTED_LANGUAGES[lang])
        markup = books_keyboard(
            [],
            _,
            category_id=None,
            show_other_languages_button=False,
            back_category_id=back_category_id,
        )

    await callback.message.edit_text(text, reply_markup=markup)
    await callback.answer()


@router.callback_query(CategoryCallback.filter())
async def show_books_in_category(callback: CallbackQuery, callback_data: CategoryCallback, _, lang: str):
    from services.recommendation import resolve_category_books

    subcategories = await db.get_subcategories(callback_data.category_id)
    if subcategories:
        names = {
            category.id: await db.get_category_name(category.id, lang)
            for category in subcategories
        }
        category_name = await db.get_category_name(callback_data.category_id, lang)
        await callback.message.edit_text(
            _("subjects_in_direction", direction=category_name),
            reply_markup=categories_keyboard(
                subcategories,
                names,
                _,
                back_category_id=0,
            ),
        )
        await callback.answer()
        return

    result = await resolve_category_books(callback_data.category_id, lang)
    category_name = await db.get_category_name(callback_data.category_id, lang)

    if result.has_primary:
        text = _("books_in_category", category=category_name, language=config.SUPPORTED_LANGUAGES[lang])
        markup = books_keyboard(
            result.primary, _,
            category_id=callback_data.category_id,
            show_other_languages_button=True,  # boshqa tillar ham bo'lishi mumkin
            language_code=lang,
            back_category_id=(await db.get_category(callback_data.category_id)).parent_id,
        )
    elif result.fallback_available:
        # ASOSIY TAVSIYA HOLATI: foydalanuvchi tilida yo'q, lekin boshqa tilda bor
        text = _("no_books_in_language", language=config.SUPPORTED_LANGUAGES[lang])
        markup = books_keyboard(
            [], _,
            category_id=callback_data.category_id,
            show_other_languages_button=True,
            language_code=lang,
            back_category_id=(await db.get_category(callback_data.category_id)).parent_id,
        )
    else:
        text = _("no_books_in_language", language=config.SUPPORTED_LANGUAGES[lang])
        markup = books_keyboard(
            [],
            _,
            category_id=None,
            show_other_languages_button=False,
            back_category_id=(await db.get_category(callback_data.category_id)).parent_id,
        )

    await callback.message.edit_text(text, reply_markup=markup)
    await callback.answer()


@router.callback_query(OtherLanguagesCallback.filter())
async def show_other_language_books(callback: CallbackQuery, callback_data: OtherLanguagesCallback, _, lang: str):
    others = await db.get_books_in_other_languages(callback_data.category_id, exclude_language=lang)

    text = _("other_language_books")
    markup = books_keyboard(
        others,
        _,
        category_id=None,
        show_other_languages_button=False,
        language_code=lang,
        back_category_id=callback_data.category_id,
    )

    await callback.message.edit_text(text, reply_markup=markup)
    await callback.answer()


@router.callback_query(BookCallback.filter())
async def send_book(callback: CallbackQuery, callback_data: BookCallback, _, lang: str):
    from services.recommendation import resolve_single_book

    resolution = await resolve_single_book(callback_data.translation_id, lang)
    translation = resolution.translation

    if translation is None:
        await callback.answer(_("book_not_found"), show_alert=True)
        return

    title = translation.title
    author = translation.author

    caption_lines = [f"📖 <b>{title}</b>"]
    if author:
        caption_lines.append(f"{_('author_label')}: {author}")

    if resolution.is_recommendation:
        # Foydalanuvchi tilida topilmagani uchun boshqa tildan tavsiya qilinmoqda
        caption_lines.insert(
            0,
            _(
                "recommendation_note",
                your_lang=config.SUPPORTED_LANGUAGES.get(lang, lang),
                found_lang=config.SUPPORTED_LANGUAGES.get(translation.language_code, translation.language_code),
            ),
        )

    caption = "\n".join(caption_lines)
    await callback.answer(_("sending_book"))

    # Kanal integratsiyasi: file_id orqali to'g'ridan-to'g'ri yuborish (eng tez usul)
    if translation.file_id:
        await callback.message.answer_document(
            document=translation.file_id,
            caption=caption,
        )
    elif translation.channel_post_url:
        # file_id mavjud bo'lmasa, kanal postiga havola yuboriladi
        await callback.message.answer(f"{caption}\n\n🔗 {translation.channel_post_url}")
    else:
        await callback.message.answer(_("no_translation_at_all"))
