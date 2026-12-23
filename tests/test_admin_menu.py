from handlers.admin import _build_admin_menu_markup


def test_admin_menu_has_local_web_dashboard_button():
    markup = _build_admin_menu_markup()

    button = next(
        button
        for row in markup.inline_keyboard
        for button in row
        if button.text == "🌐 Web adminni ochish"
    )

    assert button.url == "http://127.0.0.1:8765/"
    assert button.callback_data is None
