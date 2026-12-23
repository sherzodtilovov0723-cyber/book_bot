from aiogram.types import ReplyKeyboardMarkup

from config import config
from keyboards.inline import MAIN_MENU_ACTIONS, main_menu_keyboard
from utils.i18n_loader import translate


def test_only_uzbek_russian_and_english_are_supported():
    assert set(config.SUPPORTED_LANGUAGES) == {"uz_latn", "ru", "en"}


def test_all_supported_locales_have_menu_translations():
    for language_code in config.SUPPORTED_LANGUAGES:
        assert translate(language_code, "menu_directions")


def test_main_menu_uses_localized_reply_keyboard_for_all_supported_languages():
    for language_code in config.SUPPORTED_LANGUAGES:
        keyboard = main_menu_keyboard(
            lambda key, **kwargs: translate(language_code, key, **kwargs)
        )
        labels = [button.text for row in keyboard.keyboard for button in row]

        assert isinstance(keyboard, ReplyKeyboardMarkup)
        assert len(labels) == len(MAIN_MENU_ACTIONS)
        assert all(labels)
        assert keyboard.resize_keyboard is True
        assert keyboard.is_persistent is True


def test_unsupported_locale_falls_back_to_latin_uzbek():
    assert translate("unsupported", "menu_directions") == translate(
        "uz_latn", "menu_directions"
    )
