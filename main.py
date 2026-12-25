import asyncio
import logging

from aiogram import Bot, Dispatcher

from bot.config import TOKEN
from bot.database import db
from bot.handlers import register_routers
from bot.middlewares import antispam_middleware, subscription_middleware
from bot.services import set_bot_username

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger(__name__)


def build_dispatcher() -> Dispatcher:
    dp = Dispatcher()
    dp.message.outer_middleware(antispam_middleware)
    dp.callback_query.outer_middleware(antispam_middleware)
    dp.message.outer_middleware(subscription_middleware)
    dp.callback_query.outer_middleware(subscription_middleware)
    register_routers(dp)
    return dp


async def main() -> None:
    db.init()
    logger.info("База данных инициализирована: %s", db.path)

    bot = Bot(token=TOKEN)
    dp = build_dispatcher()

    try:
        me = await bot.get_me()
        set_bot_username(me.username)
        logger.info("Бот @%s запускается.", me.username or "your_bot")

        await bot.delete_webhook(drop_pending_updates=True)
        await dp.start_polling(
            bot,
            allowed_updates=dp.resolve_used_update_types(),
        )
    finally:
        await bot.session.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Бот остановлен.")
