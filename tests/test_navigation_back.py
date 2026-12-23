from keyboards.callback_data import NavCallback
from keyboards.inline import books_keyboard, categories_keyboard
from utils.i18n_loader import translate


def test_category_back_callback_targets_parent_category():
    markup = categories_keyboard(
        [],
        {},
        lambda key, **kwargs: translate("uz_latn", key, **kwargs),
        back_category_id=1,
    )

    back_button = markup.inline_keyboard[-1][0]
    callback = NavCallback.unpack(back_button.callback_data)

    assert callback.action == "back_category"
    assert callback.category_id == 1


def test_book_back_callback_targets_subject_category():
    markup = books_keyboard(
        [],
        lambda key, **kwargs: translate("uz_latn", key, **kwargs),
        back_category_id=2,
    )

    back_button = markup.inline_keyboard[-1][0]
    callback = NavCallback.unpack(back_button.callback_data)

    assert callback.action == "back_category"
    assert callback.category_id == 2
