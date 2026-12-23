from aiogram.types import InlineKeyboardMarkup, ReplyKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder, ReplyKeyboardBuilder

from config import config
from keyboards.callback_data import (
    LanguageCallback, CategoryCallback,
    BookCallback, OtherLanguagesCallback, NavCallback, ProgramCallback,
)
from database.models import BookTranslation, Category, CategoryType, Program
from services.program_utils import parse_program_links


MAIN_MENU_ACTIONS = (
    ("menu_directions", "directions"),
    ("menu_programs", "programs"),
    ("menu_search", "search"),
    ("menu_ai_chat", "ai_chat"),
    ("menu_change_language", "change_lang"),
)


def language_selection_keyboard() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for code, title in config.SUPPORTED_LANGUAGES.items():
        builder.button(text=title, callback_data=LanguageCallback(code=code))
    builder.adjust(1)
    return builder.as_markup()


def main_menu_keyboard(_) -> ReplyKeyboardMarkup:
    """Build the persistent chat keyboard for the localized main menu."""
    builder = ReplyKeyboardBuilder()
    for item in MAIN_MENU_ACTIONS:
        builder.button(text=_(item[0]))
    builder.adjust(2, 2, 1)
    return builder.as_markup(
        resize_keyboard=True,
        is_persistent=True,
        input_field_placeholder=_("main_menu"),
    )


def categories_keyboard(
    categories: list,
    names: dict[int, str],
    _,
    *,
    back_category_id: int | None = None,
) -> InlineKeyboardMarkup:
    """
    categories: Category obyektlar ro'yxati
    names: {category_id: localized_name} — oldindan bazadan olib kelingan
    """
    builder = InlineKeyboardBuilder()
    for cat in categories:
        builder.button(
            text=names.get(cat.id, cat.slug),
            callback_data=CategoryCallback(category_id=cat.id),
        )
    if back_category_id is not None:
        builder.button(
            text=_("back"),
            callback_data=NavCallback(
                action="back_category",
                category_id=back_category_id,
            ),
        )
    else:
        builder.button(text=_("back"), callback_data=NavCallback(action="back_to_main"))
    builder.adjust(1)
    return builder.as_markup()


def books_keyboard(
    book_translations: list,
    _,
    category_id: int | None = None,
    show_other_languages_button: bool = False,
    language_code: str | None = None,
    back_category_id: int | None = None,
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for bt in book_translations:
        title = bt.title
        label = title if len(title) <= 60 else title[:57] + "..."
        builder.button(text=f"📖 {label}", callback_data=BookCallback(translation_id=bt.id))

    if show_other_languages_button and category_id is not None:
        builder.button(
            text=_("show_other_languages"),
            callback_data=OtherLanguagesCallback(category_id=category_id),
        )

    if back_category_id is not None:
        builder.button(
            text=_("back"),
            callback_data=NavCallback(
                action="back_category",
                category_id=back_category_id,
            ),
        )
    else:
        builder.button(text=_("back"), callback_data=NavCallback(action="back_to_main"))
    builder.adjust(1)
    return builder.as_markup()


def search_results_keyboard(
    categories: list[tuple[Category, str]],
    book_translations: list[BookTranslation],
    _,
    language_code: str | None = None,
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for category, name in categories:
        icon = "🎓" if category.category_type == CategoryType.DIRECTION else "📚"
        label = name if len(name) <= 50 else name[:47] + "..."
        builder.button(
            text=f"{icon} {label}",
            callback_data=CategoryCallback(category_id=category.id),
        )
    for book in book_translations:
        title = book.title
        label = title if len(title) <= 45 else title[:42] + "..."
        builder.button(
            text=f"📖 {label} ({book.language_code})",
            callback_data=BookCallback(translation_id=book.id),
        )
    builder.button(text=_("back"), callback_data=NavCallback(action="back_to_main"))
    builder.adjust(1)
    return builder.as_markup()


def programs_keyboard(programs: list[Program], _) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for program in programs:
        label = program.title if len(program.title) <= 60 else program.title[:57] + "..."
        builder.button(
            text=f"💻 {label}",
            callback_data=ProgramCallback(program_id=program.id),
        )
    builder.button(text=_("back"), callback_data=NavCallback(action="back_to_main"))
    builder.adjust(1)
    return builder.as_markup()


def program_details_keyboard(program: Program, _) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for label, url in parse_program_links(program.links):
        builder.button(text=label[:64], url=url)
    builder.button(text=_("back"), callback_data=NavCallback(action="back_to_main"))
    builder.adjust(1)
    return builder.as_markup()
