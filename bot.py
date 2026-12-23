import asyncio
import logging

from aiohttp import web
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage

from config import config
from database.engine import async_session, init_db
from local_admin import start_local_admin
from middlewares.i18n import I18nMiddleware
from services.classification.pipeline import classify_pending_resources
from services.grouping_service import library_grouping
from services.mechanics_catalog import seed_mechanics_catalog
from handlers import (
    admin,
    admin_callback,
    ai_chat,
    books,
    categories,
    cataloging,
    search,
    start,
)


async def main() -> None:
    logging.basicConfig(level=logging.INFO)

    bot_token = config.BOT_TOKEN.strip()
    if not bot_token:
        raise RuntimeError("BOT_TOKEN bo'sh. .env faylini tekshiring.")

    await init_db()
    library_count = await library_grouping.initialize()
    logging.getLogger(__name__).info(
        "Loaded library grouping metadata: records=%s",
        library_count,
    )
    async with async_session() as session:
        await seed_mechanics_catalog(session)
        await session.commit()
    classified_count = await classify_pending_resources()
    logging.getLogger(__name__).info(
        "Startup classification completed: resources=%s",
        classified_count,
    )

    bot = Bot(
        token=bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = Dispatcher(storage=MemoryStorage())
    admin_runner: web.AppRunner | None = None

    async def start_admin_panel(**_: object) -> None:
        nonlocal admin_runner
        admin_runner = await start_local_admin(bot)

    async def stop_admin_panel(**_: object) -> None:
        nonlocal admin_runner
        runner, admin_runner = admin_runner, None
        if runner is not None:
            await runner.cleanup()

    # i18n middleware barcha message va callback_query update'lari uchun ishlaydi
    dp.message.middleware(I18nMiddleware())
    dp.callback_query.middleware(I18nMiddleware())
    dp.startup.register(start_admin_panel)
    dp.shutdown.register(stop_admin_panel)

    dp.include_router(cataloging.router)
    dp.include_router(categories.router)
    dp.include_router(ai_chat.router)
    dp.include_router(admin.router)
    dp.include_router(admin_callback.router)
    dp.include_router(search.router)
    dp.include_router(start.router)
    dp.include_router(books.router)

    try:
        await bot.delete_webhook(drop_pending_updates=True)
        await dp.start_polling(bot, close_bot_session=False)
    finally:
        try:
            if admin_runner is not None:
                await admin_runner.cleanup()
        finally:
            await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
