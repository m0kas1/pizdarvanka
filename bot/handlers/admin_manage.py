import asyncio
import logging
import re

from aiogram import Bot, F, Router, types
from aiogram.exceptions import TelegramAPIError, TelegramRetryAfter
from aiogram.fsm.context import FSMContext
from aiogram.utils.keyboard import InlineKeyboardBuilder

from bot.config import CATEGORIES, EXAMS, MAX_TOP_UP, SCHOOLS, SUPPORT_LINK
from bot.database import db, normalize_telegram_link
from bot.keyboards import (
    admin_back_keyboard,
    admin_keyboard,
    channel_link_keyboard,
)
from bot.services import (
    broadcast_lock,
    format_user_label,
    join_blocks_safely,
    resolve_subject_title,
    safe_edit_text,
)
from bot.states import (
    AdminBalanceState,
    AdminBroadcastState,
    AdminDebitState,
    AdminPromoState,
    AdminResetStatsState,
)

logger = logging.getLogger(__name__)
admin_manage_router = Router(name="admin_manage")
_background_tasks: set[asyncio.Task] = set()


# -------------------- Начисление баланса --------------------


@admin_manage_router.callback_query(F.data == "admin:balance")
async def admin_balance_start(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    await state.set_state(AdminBalanceState.waiting_for_identifier)
    if isinstance(callback.message, types.Message):
        await callback.message.answer(
            "Введите @username или Telegram ID пользователя. Для отмены: /cancel."
        )


@admin_manage_router.message(AdminBalanceState.waiting_for_identifier)
async def admin_balance_user_id(message: types.Message, state: FSMContext):
    target = await asyncio.to_thread(db.find_user, (message.text or "").strip())
    if target is None:
        await message.answer(
            "Пользователь не найден. Проверьте @username или Telegram ID."
        )
        return

    await state.update_data(
        target_user_id=int(target["user_id"]),
        target_username=target["username"],
    )
    await state.set_state(AdminBalanceState.waiting_for_amount)
    label = format_user_label(int(target["user_id"]), target["username"])
    await message.answer(
        f"Пользователь найден: {label}\n"
        f"Текущий баланс: {target['balance']} руб.\n"
        "Введите сумму начисления в рублях."
    )


@admin_manage_router.message(AdminBalanceState.waiting_for_amount)
async def admin_balance_amount(
    message: types.Message, state: FSMContext, bot: Bot
):
    value = (message.text or "").strip()
    if not value.isdigit():
        await message.answer("Введите сумму целым числом.")
        return

    amount = int(value)
    if amount <= 0 or amount > MAX_TOP_UP:
        await message.answer(f"Сумма должна быть от 1 до {MAX_TOP_UP} руб.")
        return

    data = await state.get_data()
    user_id = data.get("target_user_id")
    if not user_id:
        await state.clear()
        await message.answer("Данные операции потеряны. Начните заново.")
        return

    new_balance = await asyncio.to_thread(db.add_balance, int(user_id), amount)
    label = format_user_label(int(user_id), data.get("target_username"))
    await state.clear()

    await message.answer(
        f"Баланс пользователя {label} пополнен.\n"
        f"Начислено: {amount} руб.\n"
        f"Новый баланс: {new_balance} руб."
    )
    try:
        await bot.send_message(
            int(user_id),
            f"Администратор пополнил баланс на {amount} руб.\n"
            f"Текущий баланс: {new_balance} руб.",
        )
    except TelegramAPIError as error:
        logger.info("Не удалось уведомить пользователя: %s", error)


# -------------------- Списание баланса --------------------


@admin_manage_router.callback_query(F.data == "admin:debit")
async def admin_debit_start(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    await state.set_state(AdminDebitState.waiting_for_identifier)
    if isinstance(callback.message, types.Message):
        await callback.message.answer(
            "Введите @username или Telegram ID пользователя. Для отмены: /cancel."
        )


@admin_manage_router.message(AdminDebitState.waiting_for_identifier)
async def admin_debit_identifier(message: types.Message, state: FSMContext):
    target = await asyncio.to_thread(db.find_user, (message.text or "").strip())
    if target is None:
        await message.answer(
            "Пользователь не найден. Проверьте @username или Telegram ID."
        )
        return

    await state.update_data(
        target_user_id=int(target["user_id"]),
        target_username=target["username"],
    )
    await state.set_state(AdminDebitState.waiting_for_amount)
    label = format_user_label(int(target["user_id"]), target["username"])
    await message.answer(
        f"Пользователь найден: {label}\n"
        f"Текущий баланс: {target['balance']} руб.\n"
        "Введите сумму списания в рублях."
    )


@admin_manage_router.message(AdminDebitState.waiting_for_amount)
async def admin_debit_amount(
    message: types.Message, state: FSMContext, bot: Bot
):
    value = (message.text or "").strip()
    if not value.isdigit():
        await message.answer("Введите сумму целым числом.")
        return

    amount = int(value)
    if amount <= 0 or amount > MAX_TOP_UP:
        await message.answer(f"Сумма должна быть от 1 до {MAX_TOP_UP} руб.")
        return

    data = await state.get_data()
    user_id = data.get("target_user_id")
    if not user_id:
        await state.clear()
        await message.answer("Данные операции потеряны. Начните заново.")
        return

    status, new_balance = await asyncio.to_thread(
        db.subtract_balance, int(user_id), amount
    )
    label = format_user_label(int(user_id), data.get("target_username"))
    await state.clear()

    if status == "insufficient":
        await message.answer(
            f"Списание отменено: на балансе только {new_balance} руб."
        )
        return
    if status != "success":
        await message.answer("Пользователь не найден. Операция отменена.")
        return

    await message.answer(
        f"С баланса пользователя {label} списано {amount} руб.\n"
        f"Новый баланс: {new_balance} руб."
    )
    try:
        await bot.send_message(
            int(user_id),
            f"Администратор списал с вашего баланса {amount} руб.\n"
            f"Текущий баланс: {new_balance} руб.",
        )
    except TelegramAPIError as error:
        logger.info("Не удалось уведомить пользователя о списании: %s", error)


# -------------------- Промокоды --------------------


@admin_manage_router.callback_query(F.data == "admin:promo")
async def admin_promo_start(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    await state.set_state(AdminPromoState.waiting_for_code)
    if isinstance(callback.message, types.Message):
        await callback.message.answer(
            "Введите промокод, например SUMMER500. Для отмены: /cancel."
        )


@admin_manage_router.message(AdminPromoState.waiting_for_code)
async def admin_promo_code(message: types.Message, state: FSMContext):
    code = (message.text or "").strip().upper()
    if not (3 <= len(code) <= 32 and re.fullmatch(r"[A-Z0-9_]+", code)):
        await message.answer(
            "Код должен содержать от 3 до 32 символов: латинские буквы, цифры или _."
        )
        return

    await state.update_data(promo_code=code)
    await state.set_state(AdminPromoState.waiting_for_amount)
    await message.answer("Введите сумму промокода в рублях.")


@admin_manage_router.message(AdminPromoState.waiting_for_amount)
async def admin_promo_amount(message: types.Message, state: FSMContext):
    value = (message.text or "").strip()
    if not value.isdigit() or not (0 < int(value) <= MAX_TOP_UP):
        await message.answer(f"Введите целое число от 1 до {MAX_TOP_UP}.")
        return

    await state.update_data(promo_amount=int(value))
    await state.set_state(AdminPromoState.waiting_for_max_uses)
    await message.answer(
        "Введите максимальное число активаций (0 — без ограничений)."
    )


@admin_manage_router.message(AdminPromoState.waiting_for_max_uses)
async def admin_promo_max_uses(message: types.Message, state: FSMContext):
    value = (message.text or "").strip()
    if not value.isdigit():
        await message.answer("Введите неотрицательное целое число.")
        return

    limit = int(value)
    data = await state.get_data()
    code = data.get("promo_code")
    amount = data.get("promo_amount")
    await state.clear()

    if not code or not amount:
        await message.answer("Данные промокода потеряны.")
        return

    max_uses = None if limit == 0 else limit
    created = await asyncio.to_thread(db.create_promo, code, int(amount), max_uses)
    if not created:
        await message.answer("Такой промокод уже существует.")
        return

    limit_text = "без ограничений" if max_uses is None else str(max_uses)
    await message.answer(
        f"Промокод создан.\nКод: {code}\n"
        f"Начисление: {amount} руб.\n"
        f"Максимум активаций: {limit_text}"
    )


# -------------------- Статистика и заказы --------------------


@admin_manage_router.callback_query(F.data == "admin:stats")
async def admin_stats(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    stats = await asyncio.to_thread(db.get_stats)
    await safe_edit_text(
        callback.message,
        (
            "📊 Подробная статистика бота\n\n"
            f"👥 Всего пользователей: {stats['users']}\n"
            f"🆕 Новых за 24 часа: {stats['new_users_24h']}\n\n"
            f"🛒 Всего заказов: {stats['purchases']}\n"
            f"💳 Платных заказов: {stats['paid_orders']}\n"
            f"🎁 Бесплатных выдач: {stats['free_orders']}\n"
            f"⏳ Ожидают выдачи: {stats['pending']}\n"
            f"✅ Выдано: {stats['delivered']}\n\n"
            f"💰 Выручка: {stats['revenue']} руб.\n"
            f"💼 Суммарный баланс юзеров: {stats['total_balance']} руб.\n"
            f"🏷 Активных промокодов: {stats['active_promos']}\n"
            f"🔗 Курсов со ссылками: {stats['linked_courses']} из {stats['total_courses']}"
        ),
        admin_back_keyboard(),
    )


@admin_manage_router.callback_query(F.data == "admin:reset_stats")
async def admin_reset_stats_start(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    await state.set_state(AdminResetStatsState.waiting_for_confirmation)
    if isinstance(callback.message, types.Message):
        await callback.message.answer(
            "⚠️ Сброс статистики удалит всю историю заказов "
            "(включая раздел «История покупок» и «Мои курсы» у пользователей).\n"
            "Пользователи, балансы, цены и ссылки курсов сохранятся.\n\n"
            "Для подтверждения напишите: подтверждаю\n"
            "Для отмены напишите: отмена"
        )


@admin_manage_router.message(AdminResetStatsState.waiting_for_confirmation)
async def admin_reset_stats_confirm(message: types.Message, state: FSMContext):
    confirmation = (message.text or "").strip().casefold()
    if confirmation == "подтверждаю":
        await asyncio.to_thread(db.reset_stats)
        await state.clear()
        await message.answer(
            "✅ Статистика заказов сброшена.", reply_markup=admin_keyboard()
        )
    elif confirmation == "отмена":
        await state.clear()
        await message.answer(
            "Сброс статистики отменён.", reply_markup=admin_keyboard()
        )
    else:
        await message.answer(
            "Подтверждение не принято. Напишите «подтверждаю» или «отмена»."
        )


async def pending_orders_view():
    orders = await asyncio.to_thread(db.get_pending_orders, 15)
    if not orders:
        return "Заказов, ожидающих выдачи, нет.", admin_keyboard()

    builder = InlineKeyboardBuilder()
    blocks = []

    for order in orders:
        if order["product_type"] == "cheatsheet":
            description = "Шпаргалки [Бесплатно]"
        else:
            description = (
                f"{CATEGORIES.get(order['category_code'], '—')} / "
                f"{EXAMS.get(order['exam_code'], '—')} / "
                f"{SCHOOLS.get(order['school_code'], '—')} / "
                f"{resolve_subject_title(order)}"
            )
        blocks.append(
            f"Заказ №{order['id']} | пользователь {order['user_id']}\n"
            f"{description}\nЦена: {order['price']} руб."
        )
        builder.button(
            text=f"Отметить выданным №{order['id']}",
            callback_data=f"admin:deliver:{order['id']}",
        )

    builder.button(text="← В админ-панель", callback_data="admin:back")
    builder.adjust(1)
    return join_blocks_safely("Заказы к выдаче:", blocks), builder.as_markup()


@admin_manage_router.callback_query(F.data == "admin:pending")
async def admin_pending(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    text, keyboard = await pending_orders_view()
    await safe_edit_text(callback.message, text, keyboard)


@admin_manage_router.callback_query(F.data.startswith("admin:deliver:"))
async def admin_deliver_order(
    callback: types.CallbackQuery, state: FSMContext, bot: Bot
):
    await state.clear()
    parts = (callback.data or "").split(":")
    if len(parts) != 3 or not parts[2].isdigit():
        await callback.answer("Некорректный номер заказа.", show_alert=True)
        return

    order_id = int(parts[2])
    row, changed = await asyncio.to_thread(db.mark_order_delivered, order_id)

    if row is None:
        await callback.answer("Заказ не найден.", show_alert=True)
        return
    if not changed:
        await callback.answer("Заказ уже отмечен как выданный.", show_alert=True)
        return

    await callback.answer(f"Заказ №{order_id} отмечен как выданный.")
    resolved_url = normalize_telegram_link(row["access_url"])
    try:
        reply_markup = channel_link_keyboard(resolved_url) if resolved_url else None
        await bot.send_message(
            int(row["user_id"]),
            f"Заказ №{order_id} отмечен как выданный.\n"
            f"Если нужна помощь, напишите: {SUPPORT_LINK}",
            reply_markup=reply_markup,
        )
    except TelegramAPIError as error:
        logger.info("Не удалось уведомить пользователя: %s", error)

    text, keyboard = await pending_orders_view()
    await safe_edit_text(callback.message, text, keyboard)


# -------------------- Рассылка (текст + медиа) --------------------


async def _run_broadcast(source_message: types.Message) -> None:
    async with broadcast_lock:
        user_ids = await asyncio.to_thread(db.get_all_user_ids)
        await source_message.answer(
            f"Начинаю рассылку для {len(user_ids)} пользователей."
        )

        sent = 0
        failed = 0

        for user_id in user_ids:
            try:
                await source_message.copy_to(user_id)
                sent += 1
            except TelegramRetryAfter as error:
                await asyncio.sleep(error.retry_after)
                try:
                    await source_message.copy_to(user_id)
                    sent += 1
                except TelegramAPIError:
                    failed += 1
            except TelegramAPIError:
                failed += 1

            await asyncio.sleep(0.05)

        await source_message.answer(
            f"Рассылка завершена.\nОтправлено: {sent}\nОшибок: {failed}"
        )


@admin_manage_router.callback_query(F.data == "admin:broadcast")
async def admin_broadcast_start(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    if broadcast_lock.locked():
        await callback.answer(
            "Рассылка уже выполняется. Дождитесь завершения.", show_alert=True
        )
        return

    await callback.answer()
    await state.set_state(AdminBroadcastState.waiting_for_text)
    if isinstance(callback.message, types.Message):
        await callback.message.answer(
            "Отправьте сообщение для рассылки (текст, фото, видео, документ с подписью или форматированием).\n"
            "Для отмены: /cancel."
        )


@admin_manage_router.message(AdminBroadcastState.waiting_for_text)
async def admin_broadcast_send(message: types.Message, state: FSMContext):
    if broadcast_lock.locked():
        await state.clear()
        await message.answer("Другая рассылка уже выполняется. Попробуйте позже.")
        return

    has_content = bool(
        message.text
        or message.caption
        or message.photo
        or message.video
        or message.document
        or message.audio
        or message.voice
        or message.video_note
        or message.animation
        or message.sticker
    )
    if not has_content:
        await message.answer(
            "Нельзя разослать пустое сообщение. Отправьте контент или /cancel."
        )
        return

    await state.clear()
    task = asyncio.create_task(_run_broadcast(message))
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
