from aiogram import Dispatcher, Router

from bot.filters import AdminFilter
from bot.handlers.admin_catalog import admin_catalog_router
from bot.handlers.admin_manage import admin_manage_router
from bot.handlers.catalog import catalog_router
from bot.handlers.common import common_router
from bot.handlers.profile import profile_router


def register_routers(dp: Dispatcher) -> None:
    admin_router = Router(name="admin")
    admin_router.message.filter(AdminFilter())
    admin_router.callback_query.filter(AdminFilter())
    admin_router.include_router(admin_catalog_router)
    admin_router.include_router(admin_manage_router)

    dp.include_router(common_router)
    dp.include_router(admin_router)
    dp.include_router(catalog_router)
    # profile_router регистрируется последним, так как содержит fallback unknown_message
    dp.include_router(profile_router)
