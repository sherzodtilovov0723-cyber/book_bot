from aiogram import Router, F
from aiogram.filters import CommandStart
from aiogram.types import Message, CallbackQuery

from database import requests as db
from keyboards.callback_data import LanguageCallback, NavCallback
from keyboards.inline import language_selection_keyboard, main_menu_keyboard
from states.states import NavigationStates

router = Router(name="start")


@router.message(CommandStart())
async def cmd_start(message: Message, _, state):
    await db.get_or_create_user(
        telegram_id=message.from_user.id,
        full_name=message.from_user.full_name,
        username=message.from_user.username,
    )
    await state.set_state(NavigationStates.choosing_language)
    # Diqqat: bu yerda `_` joriy (hozirgi bazadagi) til bo'yicha ishlaydi,
    # shu sabab birinchi marta kirganda ham tushunarli bo'lishi uchun
    # xabar ikki tilda emas, neytral matn bilan ko'rsatiladi.
    await message.answer(
        "🌐 Tilni tanlang / Выберите язык / Choose your language:",
        reply_markup=language_selection_keyboard(),
    )


@router.callback_query(LanguageCallback.filter())
async def process_language_selection(callback: CallbackQuery, callback_data: LanguageCallback, state):
    await db.set_user_language(callback.from_user.id, callback_data.code)

    # Tanlangan tilda darhol tarjima qilish uchun yangi `_` yasaymiz
    from utils.i18n_loader import translate
    _ = lambda key, **kw: translate(callback_data.code, key, **kw)

    await state.set_state(NavigationStates.main_menu)
    await callback.message.edit_text(_("language_set"))
    await callback.message.answer(_("main_menu"), reply_markup=main_menu_keyboard(_))
    await callback.answer()


@router.callback_query(NavCallback.filter(F.action == "back_to_main"))
async def back_to_main_menu(callback: CallbackQuery, _, state):
    await state.set_state(NavigationStates.main_menu)
    await callback.message.edit_text(_("main_menu"))
    await callback.message.answer(
        _("main_menu"),
        reply_markup=main_menu_keyboard(_),
    )
    await callback.answer()
