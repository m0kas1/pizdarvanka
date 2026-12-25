from aiogram import types
from aiogram.filters import BaseFilter

from bot.config import ADMIN_ID


class AdminFilter(BaseFilter):
    async def __call__(self, event: types.TelegramObject) -> bool:
        user = getattr(event, "from_user", None)
        return bool(user and user.id == ADMIN_ID)
