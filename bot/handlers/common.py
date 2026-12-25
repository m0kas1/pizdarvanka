import asyncio
from typing import Optional

from aiogram import Bot, F, Router, types
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandObject, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext

from bot.config import REFERRAL_BONUS, WELCOME_IMAGE_PATH
from bot.database import db
from bot.keyboards import main_menu
from bot.middlewares import (
    check_channel_subscription,
    send_subscription_gate,
    subscription_middleware,
)
from bot.services import notify_admin_new_user, send_banner, welcome_text

common_router = Router(name="common")


async def activate_user(
    bot: Bot,
    user: types.User,
    message: types.Message,
    referrer_id: Optional[int] = None,
) -> None:
    is_new, referral_applied = await asyncio.to_thread(
        db.register_user, user.id, referrer_id, user.username
    )
    subscription_middleware.mark_username_known(user.id, user.username)

    text = welcome_text(user.first_name)
    if is_new and referral_applied:
        text += f"\n\nПригласившему пользователю начислен бонус {REFERRAL_BONUS} руб."

    if is_new:
        await notify_admin_new_user(bot, user)

    await send_banner(message, WELCOME_IMAGE_PATH, text, main_menu(user.id))


@common_router.message(StateFilter("*"), Command("cancel"))
async def cancel_action(message: types.Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "Текущее действие отменено.",
        reply_markup=main_menu(message.from_user.id),
    )


@common_router.message(StateFilter("*"), CommandStart())
async def command_start(
    message: types.Message, command: CommandObject, state: FSMContext, bot: Bot
):
    await state.clear()

    referrer_id = None
    payload = (command.args or "").strip()
    if payload.startswith("ref_") and payload[4:].isdigit():
        referrer_id = int(payload[4:])

    subscribed = await check_channel_subscription(bot, message.from_user.id)
    if subscribed is not True:
        subscription_middleware.invalidate(message.from_user.id)
        await send_subscription_gate(
            message,
            referrer_id=referrer_id,
            check_unavailable=subscribed is None,
        )
        return

    subscription_middleware.set_cached(message.from_user.id, True)
    await activate_user(bot, message.from_user, message, referrer_id)


@common_router.callback_query(F.data.startswith("check_subscription"))
async def check_subscription_callback(
    callback: types.CallbackQuery, state: FSMContext, bot: Bot
):
    await state.clear()
    subscribed = await check_channel_subscription(bot, callback.from_user.id)
    if subscribed is not True:
        subscription_middleware.invalidate(callback.from_user.id)
        msg = (
            "Не удалось проверить подписку. Попробуйте позже."
            if subscribed is None
            else "Подписка пока не найдена. Подпишитесь и попробуйте снова."
        )
        await callback.answer(msg, show_alert=True)
        return

    subscription_middleware.set_cached(callback.from_user.id, True)

    referrer_id = None
    parts = (callback.data or "").split(":", maxsplit=1)
    if len(parts) == 2 and parts[1].isdigit() and int(parts[1]) > 0:
        referrer_id = int(parts[1])

    await callback.answer("Подписка подтверждена!")
    if isinstance(callback.message, types.Message):
        try:
            await callback.message.edit_reply_markup(reply_markup=None)
        except TelegramBadRequest:
            pass
        await activate_user(bot, callback.from_user, callback.message, referrer_id)
