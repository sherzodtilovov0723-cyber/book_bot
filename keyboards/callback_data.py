from aiogram.filters.callback_data import CallbackData


class LanguageCallback(CallbackData, prefix="lang"):
    code: str


class MenuCallback(CallbackData, prefix="menu"):
    action: str  # subjects | directions | programs | change_lang


class CategoryCallback(CallbackData, prefix="cat"):
    category_id: int


class BookCallback(CallbackData, prefix="book"):
    translation_id: int


class ProgramCallback(CallbackData, prefix="program"):
    program_id: int


class OtherLanguagesCallback(CallbackData, prefix="otherlang"):
    category_id: int


class NavCallback(CallbackData, prefix="nav"):
    action: str  # back_to_main | back_category
    category_id: int = 0


class CatalogCallback(CallbackData, prefix="catalog"):
    action: str
    item_id: int = 0


class MaterialCallback(CallbackData, prefix="material"):
    action: str
    item_id: int
