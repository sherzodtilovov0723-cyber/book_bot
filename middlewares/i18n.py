from typing import Any, Awaitable, Callable, Dict

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject, User as AiogramUser

from config import config
from database.requests import get_user_language
from utils.i18n_loader import translate


class I18nMiddleware(BaseMiddleware):
    """
    Har bir handler chaqirilishidan oldin:
      1. Foydalanuvchining bazadagi tilini o'qiydi (agar bo'lmasa -> default).
      2. data["lang"]  -> joriy til kodi ('ru', 'en', ...)
      3. data["_"]     -> tayyor tarjima funksiyasi: _("main_menu")
    Shu tufayli handler'lar ichida hardcoded matn ishlatilmaydi.
    """

    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any],
    ) -> Any:
        aiogram_user: AiogramUser | None = data.get("event_from_user")

        lang_code = config.DEFAULT_LANGUAGE
        if aiogram_user is not None:
            db_lang = await get_user_language(aiogram_user.id)
            if db_lang in config.SUPPORTED_LANGUAGES:
                lang_code = db_lang

        data["lang"] = lang_code
        data["_"] = lambda key, **kwargs: translate(lang_code, key, **kwargs)

        return await handler(event, data)
