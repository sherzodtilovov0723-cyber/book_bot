from config import config
from handlers.admin import _build_language_keyboard


def test_book_language_keyboard_contains_all_supported_languages():
    assert set(config.SUPPORTED_LANGUAGES) == {"uz_latn", "ru", "en"}
    keyboard = _build_language_keyboard("admin:book_language")
    callback_data = {
        button.callback_data
        for row in keyboard.inline_keyboard
        for button in row
    }

    assert {
        f"admin:book_language:{language_code}"
        for language_code in config.SUPPORTED_LANGUAGES
    }.issubset(callback_data)


def test_material_language_keyboard_keeps_material_id_in_callback():
    keyboard = _build_language_keyboard("admin:set_material_language:123")
    callback_data = {
        button.callback_data
        for row in keyboard.inline_keyboard
        for button in row
    }

    assert "admin:set_material_language:123:ru" in callback_data
