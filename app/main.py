from __future__ import annotations

import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.redis import RedisStorage

from app.config import settings
from app.db.engine import async_session, init_db
from app.db.seed import seed_defaults
from app.handlers import admin, chat, files
from app.middlewares import DbSessionMiddleware, ErrorLoggingMiddleware

logging.basicConfig(
    level=getattr(logging, settings.log_level.upper(), logging.INFO),
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger(__name__)


async def main() -> None:
    await init_db()
    async with async_session() as session:
        await seed_defaults(session)
    logger.info("Database initialized and default providers/models seeded.")

    bot = Bot(token=settings.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    storage = RedisStorage.from_url(settings.redis_url)
    dp = Dispatcher(storage=storage)

    dp.update.middleware(DbSessionMiddleware())
    dp.update.middleware(ErrorLoggingMiddleware())

    dp.include_router(admin.router)
    dp.include_router(files.router)
    dp.include_router(chat.router)

    await bot.delete_webhook(drop_pending_updates=True)
    logger.info("Starting polling…")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
