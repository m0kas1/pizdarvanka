import asyncio

from aiogram import F, Router, types
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.utils.keyboard import InlineKeyboardBuilder

from bot.config import CATEGORIES, EXAMS, REFERRAL_BONUS, SCHOOLS, SUPPORT_LINK
from bot.database import db
from bot.keyboards import (
    about_keyboard,
    back_profile_keyboard,
    main_menu,
    profile_keyboard,
)
from bot.middlewares import subscription_middleware
from bot.services import (
    format_order,
    get_bot_username,
    join_blocks_safely,
    profile_text,
    safe_edit_text,
)
from bot.states import PromoState

profile_router = Router(name="profile")


@profile_router.message(StateFilter("*"), F.text == "Личный кабинет")
async def show_profile(message: types.Message, state: FSMContext):
    await state.clear()
    balance, referrals = await asyncio.to_thread(
        db.get_profile, message.from_user.id, message.from_user.username
    )
    subscription_middleware.mark_username_known(
        message.from_user.id, message.from_user.username
    )
    await message.answer(
        profile_text(message.from_user.id, balance, referrals),
        reply_markup=profile_keyboard(),
    )


@profile_router.callback_query(F.data == "back:profile")
async def back_to_profile(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    balance, referrals = await asyncio.to_thread(
        db.get_profile, callback.from_user.id, callback.from_user.username
    )
    subscription_middleware.mark_username_known(
        callback.from_user.id, callback.from_user.username
    )
    await safe_edit_text(
        callback.message,
        profile_text(callback.from_user.id, balance, referrals),
        profile_keyboard(),
    )


@profile_router.callback_query(F.data == "my_courses")
async def show_my_courses(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    courses = await asyncio.to_thread(db.get_user_courses, callback.from_user.id)

    if not courses:
        await safe_edit_text(
            callback.message,
            "У вас пока нет купленных курсов.\nОткройте «Курсы» в меню, чтобы выбрать программу.",
            back_profile_keyboard(),
        )
        return

    builder = InlineKeyboardBuilder()
    lines = ["📚 Ваши купленные курсы:"]
    for item in courses:
        cat_name = CATEGORIES.get(item["category_code"], "Курс")
        exam_name = EXAMS.get(item["exam_code"], "—")
        school_name = SCHOOLS.get(item["school_code"], "—")
        title = item["title"]
        if item["access_url"]:
            builder.button(
                text=f"🔗 {title} ({school_name}, {exam_name})",
                url=item["access_url"],
            )
        else:
            lines.append(
                f"⏳ {cat_name} / {exam_name} / {school_name} / {title} — ссылка скоро появится (заказ №{item['order_id']})"
            )

    builder.button(text="← Назад в личный кабинет", callback_data="back:profile")
    builder.adjust(1)
    await safe_edit_text(callback.message, "\n\n".join(lines), builder.as_markup())


@profile_router.callback_query(F.data == "history")
async def show_history(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    orders = await asyncio.to_thread(db.get_history, callback.from_user.id, 10)
    if not orders:
        text = "История заказов пока пуста."
    else:
        text = join_blocks_safely(
            "Последние заказы:",
            [format_order(order) for order in orders],
        )
    await safe_edit_text(callback.message, text, back_profile_keyboard())


@profile_router.callback_query(F.data == "referrals")
async def show_referrals(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    _, referral_count = await asyncio.to_thread(
        db.get_profile, callback.from_user.id, callback.from_user.username
    )
    link = f"https://t.me/{get_bot_username()}?start=ref_{callback.from_user.id}"
    await safe_edit_text(
        callback.message,
        (
            "Реферальная система\n\n"
            f"Приглашено пользователей: {referral_count}\n"
            f"Бонус за приглашение: {REFERRAL_BONUS} руб.\n\n"
            f"Ваша ссылка:\n{link}\n\n"
            "Отправьте её знакомым."
        ),
        back_profile_keyboard(),
    )


async def send_topup_info(user_id: int, message: types.Message) -> None:
    await message.answer(
        "Пополнение баланса\n\n"
        "Переведите нужную сумму администратору, "
        "затем отправьте ему чек и свой Telegram ID.\n\n"
        f"Ваш ID: {user_id}\n"
        f"Поддержка: {SUPPORT_LINK}"
    )


@profile_router.message(StateFilter("*"), F.text == "Пополнить баланс")
async def topup_from_menu(message: types.Message, state: FSMContext):
    await state.clear()
    await send_topup_info(message.from_user.id, message)


@profile_router.callback_query(F.data == "topup")
async def topup_from_profile(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    if isinstance(callback.message, types.Message):
        await send_topup_info(callback.from_user.id, callback.message)


@profile_router.callback_query(F.data == "enter_promo")
async def enter_promo(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    await state.set_state(PromoState.waiting_for_code)
    if isinstance(callback.message, types.Message):
        await callback.message.answer(
            "Введите промокод. Для отмены отправьте /cancel."
        )


@profile_router.message(PromoState.waiting_for_code)
async def process_promo(message: types.Message, state: FSMContext):
    code = (message.text or "").strip().upper()
    if not code:
        await message.answer("Промокод не может быть пустым.")
        return

    status, amount = await asyncio.to_thread(
        db.redeem_promo, message.from_user.id, code
    )

    if status == "ok":
        await state.clear()
        await message.answer(f"Промокод активирован. Начислено {amount} руб.")
    elif status == "already_used":
        await message.answer(
            "Вы уже использовали этот промокод. Введите другой или отправьте /cancel."
        )
    elif status == "unavailable":
        await message.answer("Этот промокод больше недоступен.")
    else:
        await message.answer("Промокод не найден. Попробуйте ещё раз.")


@profile_router.message(StateFilter("*"), F.text == "О нас")
async def show_about(message: types.Message, state: FSMContext):
    await state.clear()
    text = (
        "О нашем сервисе\n\n"
        "Мы собрали в одном месте материалы для подготовки "
        "к ЕГЭ и ОГЭ: полугодовые курсы, интенсивные курсы "
        "и бесплатные шпаргалки.\n\n"
        "Почему выбирают нас:\n"
        "💸 Выгодные условия по сравнению с полной стоимостью.\n"
        "⚡ Быстрая выдача ссылок после оформления заказа.\n"
        "📚 Домашние работы, конспекты и скрипты в одном месте.\n"
        "🧭 Удобный каталог по экзаменам, школам и предметам.\n"
        "🎁 Промокоды и реферальные бонусы.\n"
        "💬 Поддержка по любым вопросам.\n\n"
        "Чтобы начать, откройте «Курсы» и выберите формат подготовки."
    )
    await message.answer(text, reply_markup=about_keyboard())


@profile_router.message(F.text)
async def unknown_message(message: types.Message):
    await message.answer(
        "Выберите нужный раздел с помощью кнопок меню.",
        reply_markup=main_menu(message.from_user.id),
    )
