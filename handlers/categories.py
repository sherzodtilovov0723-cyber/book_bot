from html import escape

from aiogram import F, Router
from aiogram.types import CallbackQuery, Message

from config import config
from database import requests as db
from database.engine import async_session
from database.models import CategoryType
from keyboards.callback_data import MenuCallback, ProgramCallback
from keyboards.inline import (
    MAIN_MENU_ACTIONS,
    categories_keyboard,
    language_selection_keyboard,
    main_menu_keyboard,
    program_details_keyboard,
    programs_keyboard,
)
from states.states import NavigationStates
from utils.i18n_loader import translate

router = Router(name="categories")

MENU_ACTION_TO_TYPE = {
    "subjects": CategoryType.SUBJECT,
    "directions": CategoryType.DIRECTION,
}
MAIN_MENU_TEXT_TO_ACTION = {
    translate(language_code, translation_key): action
    for language_code in config.SUPPORTED_LANGUAGES
    for translation_key, action in MAIN_MENU_ACTIONS
}


async def _handle_menu_action(
    action: str,
    message: Message,
    lang: str,
    _,
    state,
) -> None:
    if action == "change_lang":
        await state.set_state(NavigationStates.choosing_language)
        await message.answer(
            _("choose_language"), reply_markup=language_selection_keyboard()
        )
        return

    if action == "search":
        await state.set_state(NavigationStates.searching_catalog)
        await message.answer(
            _("search_prompt"),
            reply_markup=main_menu_keyboard(_),
        )
        return

    if action == "ai_chat":
        from services.ai_chat import ai_chat_service

        if not ai_chat_service.configured:
            await message.answer(
                _("ai_not_configured"),
                reply_markup=main_menu_keyboard(_),
            )
            return
        await state.set_data({"ai_history": []})
        await state.set_state(NavigationStates.ai_chat)
        await message.answer(_("ai_chat_prompt"), reply_markup=main_menu_keyboard(_))
        return

    if action == "programs":
        programs = await db.get_programs()
        await message.answer(
            _("programs_list") if programs else _("programs_empty"),
            reply_markup=programs_keyboard(programs, _),
        )
        return

    category_type = MENU_ACTION_TO_TYPE.get(action)
    if category_type is None:
        return

    if category_type == CategoryType.SUBJECT:
        directions = await db.get_root_categories(
            category_type=CategoryType.DIRECTION
        )
        categories = (
            await db.get_subcategories(directions[0].id)
            if directions
            else []
        )
    else:
        categories = await db.get_root_categories(category_type=category_type)
    names = {
        category.id: await db.get_category_name(category.id, lang)
        for category in categories
    }
    await state.update_data(category_type=action)
    await state.set_state(NavigationStates.browsing_category)
    await message.answer(
        _("main_menu"),
        reply_markup=categories_keyboard(categories, names, _),
    )


@router.message(F.text.in_(tuple(MAIN_MENU_TEXT_TO_ACTION)))
async def process_chat_menu(message: Message, lang: str, _, state) -> None:
    action = MAIN_MENU_TEXT_TO_ACTION.get(message.text or "")
    if action is None:
        return
    await _handle_menu_action(action, message, lang, _, state)


@router.callback_query(MenuCallback.filter())
async def process_main_menu(
    callback: CallbackQuery,
    callback_data: MenuCallback,
    _,
    lang: str,
    state,
):
    await _handle_menu_action(
        callback_data.action,
        callback.message,
        lang,
        _,
        state,
    )
    await callback.answer()


@router.callback_query(ProgramCallback.filter())
async def show_program(
    callback: CallbackQuery,
    callback_data: ProgramCallback,
    _,
):
    from database.models import Program

    async with async_session() as session:
        program = await session.get(Program, callback_data.program_id)
    if program is None:
        await callback.answer(_("program_not_found"), show_alert=True)
        return

    text = (
        f"<b>💻 {escape(program.title)}</b>\n\n"
        f"<b>{escape(_('program_description_label'))}</b>\n"
        f"{escape(program.description or _('not_provided'))}\n\n"
        f"<b>{escape(_('program_guide_label'))}</b>\n"
        f"{escape(program.guide or _('not_provided'))}"
    )
    await callback.message.edit_text(
        text,
        reply_markup=program_details_keyboard(program, _),
    )
    await callback.answer()
