import asyncio

from aiogram import Bot, F, Router, types
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.utils.keyboard import InlineKeyboardBuilder

from bot.config import (
    BANNER_CHEATS_PATH,
    BANNER_EXAM_PATH,
    BANNER_FORMAT_PATH,
    BANNER_SCHOOL_PATH,
    BANNER_SUBJECT_PATH,
    BANNER_TRANSITION_DELAY,
    CATEGORIES,
    EXAMS,
    PAID_CATEGORIES,
    SCHOOLS,
    SUPPORT_LINK,
)
from bot.database import db, normalize_telegram_link, parse_course_key
from bot.keyboards import (
    categories_keyboard,
    channel_link_keyboard,
    confirm_purchase_keyboard,
    exams_keyboard,
    main_menu,
    owned_course_keyboard,
    schools_keyboard,
    subjects_keyboard,
)
from bot.middlewares import subscription_middleware
from bot.services import (
    category_exam_title,
    notify_admin,
    send_banner,
    send_callback_banner,
)

catalog_router = Router(name="catalog")


@catalog_router.message(StateFilter("*"), F.text == "Курсы")
async def show_courses(message: types.Message, state: FSMContext):
    await state.clear()
    await send_banner(
        message,
        BANNER_FORMAT_PATH,
        "Выберите формат подготовки:",
        categories_keyboard(),
    )


@catalog_router.callback_query(F.data == "back:menu")
async def back_to_main_menu(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    if isinstance(callback.message, types.Message):
        try:
            await callback.message.delete()
        except TelegramAPIError:
            pass
        if BANNER_TRANSITION_DELAY > 0:
            await asyncio.sleep(BANNER_TRANSITION_DELAY)
        await callback.message.answer(
            "Вы вернулись в главное меню. Выберите нужный раздел ниже.",
            reply_markup=main_menu(callback.from_user.id),
        )


@catalog_router.callback_query(F.data == "back:categories")
async def back_to_categories(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    await send_callback_banner(
        callback,
        BANNER_FORMAT_PATH,
        "Выберите формат подготовки:",
        categories_keyboard(),
    )


@catalog_router.callback_query(F.data.startswith("category:"))
async def select_category(
    callback: types.CallbackQuery, state: FSMContext, bot: Bot
):
    await state.clear()
    parts = (callback.data or "").split(":", 1)
    if len(parts) != 2 or parts[1] not in CATEGORIES:
        await callback.answer("Категория не найдена.", show_alert=True)
        return

    category_code = parts[1]
    if category_code == "cheats":
        await issue_free_cheatsheets(callback, bot)
        return

    await callback.answer()
    await send_callback_banner(
        callback,
        BANNER_EXAM_PATH,
        f"{CATEGORIES[category_code]}\n\nВыберите экзамен:",
        exams_keyboard(category_code),
    )


@catalog_router.callback_query(F.data.startswith("exam:"))
async def select_exam(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    parts = (callback.data or "").split(":")
    if len(parts) != 3 or parts[1] not in PAID_CATEGORIES or parts[2] not in EXAMS:
        await callback.answer("Экзамен не найден.", show_alert=True)
        return

    _, category_code, exam_code = parts
    await callback.answer()
    await send_callback_banner(
        callback,
        BANNER_SCHOOL_PATH,
        f"{category_exam_title(category_code, exam_code)}\n\nВыберите онлайн-школу:",
        schools_keyboard(category_code, exam_code),
    )


@catalog_router.callback_query(F.data.startswith("school:"))
async def select_school(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    parts = (callback.data or "").split(":")
    if (
        len(parts) != 4
        or parts[1] not in PAID_CATEGORIES
        or parts[2] not in EXAMS
        or parts[3] not in SCHOOLS
    ):
        await callback.answer("Некорректные данные школы.", show_alert=True)
        return

    _, category_code, exam_code, school_code = parts
    courses = await asyncio.to_thread(
        db.get_courses_for_school, category_code, exam_code, school_code
    )
    owned_keys = await asyncio.to_thread(
        db.get_owned_course_keys, callback.from_user.id
    )
    await callback.answer()

    if courses:
        caption = (
            f"{category_exam_title(category_code, exam_code)}\n"
            f"Школа: {SCHOOLS[school_code]}\n\n"
            "Выберите предмет:"
        )
    else:
        caption = (
            f"{category_exam_title(category_code, exam_code)}\n"
            f"Школа: {SCHOOLS[school_code]}\n\n"
            "В этом разделе пока нет доступных курсов."
        )

    await send_callback_banner(
        callback,
        BANNER_SUBJECT_PATH,
        caption,
        subjects_keyboard(category_code, exam_code, courses, owned_keys),
    )


@catalog_router.callback_query(F.data.startswith("preview:"))
async def preview_course(callback: types.CallbackQuery, state: FSMContext):
    """Экран подтверждения с актуальной ценой и проверкой, куплен ли курс ранее."""
    await state.clear()
    key = (callback.data or "").split(":", 1)[1]
    parsed = parse_course_key(key)
    if not parsed:
        await callback.answer("Курс не найден.", show_alert=True)
        return

    course = await asyncio.to_thread(db.get_course, key)
    if not course:
        await callback.answer("Этот курс больше недоступен.", show_alert=True)
        return

    category_code, exam_code, school_code, subject_code = parsed
    existing_purchase = await asyncio.to_thread(
        db.get_course_purchase,
        callback.from_user.id,
        category_code,
        exam_code,
        school_code,
        subject_code,
    )

    if existing_purchase:
        effective_url = course["access_url"] or existing_purchase["access_url"]
        await callback.answer()
        if effective_url:
            caption = (
                "✅ Вы уже приобрели этот курс\n\n"
                f"Формат: {CATEGORIES[category_code]}\n"
                f"Экзамен: {EXAMS[exam_code]}\n"
                f"Школа: {SCHOOLS[school_code]}\n"
                f"Предмет: {course['title']}\n\n"
                f"Заказ №{existing_purchase['id']}. Повторная оплата не требуется."
            )
        else:
            caption = (
                "✅ Вы уже оплатили этот курс\n\n"
                f"Формат: {CATEGORIES[category_code]}\n"
                f"Экзамен: {EXAMS[exam_code]}\n"
                f"Школа: {SCHOOLS[school_code]}\n"
                f"Предмет: {course['title']}\n\n"
                f"Заказ №{existing_purchase['id']}. Ссылка на курс скоро будет добавлена. "
                f"По вопросам пишите в поддержку: {SUPPORT_LINK}"
            )
        await send_callback_banner(
            callback,
            BANNER_SUBJECT_PATH,
            caption,
            owned_course_keyboard(key, effective_url),
        )
        return

    balance, _ = await asyncio.to_thread(
        db.get_profile, callback.from_user.id, callback.from_user.username
    )
    subscription_middleware.mark_username_known(
        callback.from_user.id, callback.from_user.username
    )

    await callback.answer()
    await send_callback_banner(
        callback,
        BANNER_SUBJECT_PATH,
        (
            "Подтверждение заказа\n\n"
            f"Формат: {CATEGORIES[category_code]}\n"
            f"Экзамен: {EXAMS[exam_code]}\n"
            f"Школа: {SCHOOLS[school_code]}\n"
            f"Предмет: {course['title']}\n\n"
            f"Стоимость: {course['price']} руб.\n"
            f"Ваш баланс: {balance} руб."
        ),
        confirm_purchase_keyboard(key, course["price"]),
    )


async def issue_free_cheatsheets(
    callback: types.CallbackQuery, bot: Bot
) -> None:
    raw_url = await asyncio.to_thread(db.get_setting, "cheatsheets_url")
    access_url = normalize_telegram_link(raw_url)

    status, _balance, order_id, _order_status, effective_url = await asyncio.to_thread(
        db.create_order,
        callback.from_user.id,
        "cheats",
        "",
        "cheatsheet",
        "free",
        "all",
        "Шпаргалки [Бесплатно]",
        0,
        callback.id,
        access_url,
        callback.from_user.username,
    )
    subscription_middleware.mark_username_known(
        callback.from_user.id, callback.from_user.username
    )

    await callback.answer("Стоимость: 0 рублей.")
    if not isinstance(callback.message, types.Message):
        return

    if effective_url:
        await send_callback_banner(
            callback,
            BANNER_CHEATS_PATH,
            (
                f"Шпаргалки оформлены бесплатно. Заказ №{order_id}.\n\n"
                "Баланс не списывался. Нажмите кнопку, чтобы открыть канал."
            ),
            channel_link_keyboard(effective_url, "back:categories"),
        )
    else:
        builder = InlineKeyboardBuilder()
        builder.button(text="← Назад к категориям", callback_data="back:categories")
        await send_callback_banner(
            callback,
            BANNER_CHEATS_PATH,
            (
                "Шпаргалки стоят 0 рублей. Баланс не списывается.\n\n"
                "Ссылка на канал пока не добавлена. "
                f"Напишите в поддержку: {SUPPORT_LINK}"
            ),
            builder.as_markup(),
        )

    if status == "success":
        await notify_admin(bot, order_id, callback.from_user, "Шпаргалки [Бесплатно]", 0)


@catalog_router.callback_query(F.data.startswith("buy:"))
async def buy_course(
    callback: types.CallbackQuery, state: FSMContext, bot: Bot
):
    await state.clear()
    key = (callback.data or "").split(":", 1)[1]
    parsed = parse_course_key(key)
    if not parsed:
        await callback.answer("Некорректные данные покупки.", show_alert=True)
        return

    course = await asyncio.to_thread(db.get_course, key)
    if not course:
        await callback.answer("Этот курс больше недоступен.", show_alert=True)
        return

    category_code, exam_code, school_code, subject_code = parsed
    price = course["price"]
    access_url = course["access_url"]
    subject_title = course["title"]

    status, balance, order_id, _, effective_url = await asyncio.to_thread(
        db.create_order,
        callback.from_user.id,
        category_code,
        exam_code,
        "course",
        school_code,
        subject_code,
        subject_title,
        price,
        callback.id,
        access_url,
        callback.from_user.username,
    )
    subscription_middleware.mark_username_known(
        callback.from_user.id, callback.from_user.username
    )

    if status == "insufficient":
        await callback.answer(
            f"Недостаточно средств. Баланс: {balance} руб.; стоимость: {price} руб.",
            show_alert=True,
        )
        return

    if status == "already_processed":
        await callback.answer("Эта покупка уже обработана.", show_alert=True)
        return

    if status == "already_owned":
        await callback.answer("Вы уже приобрели этот курс ранее!", show_alert=True)
        if isinstance(callback.message, types.Message):
            try:
                await callback.message.delete()
            except TelegramAPIError:
                pass
            if effective_url:
                await callback.message.answer(
                    f"Вы уже купили курс «{subject_title}» (заказ №{order_id}). Повторно списывать средства не нужно.",
                    reply_markup=owned_course_keyboard(key, effective_url),
                )
            else:
                await callback.message.answer(
                    f"Вы уже оплатили курс «{subject_title}» (заказ №{order_id}).\n"
                    f"Ссылка пока не добавлена — обратитесь в поддержку: {SUPPORT_LINK}",
                    reply_markup=owned_course_keyboard(key, None),
                )
        return

    await callback.answer("Покупка оформлена!")

    if isinstance(callback.message, types.Message):
        try:
            await callback.message.delete()
        except TelegramAPIError:
            pass
        if BANNER_TRANSITION_DELAY > 0:
            await asyncio.sleep(BANNER_TRANSITION_DELAY)

        if effective_url:
            await callback.message.answer(
                f"Оплата прошла. Заказ №{order_id}.\nОстаток баланса: {balance} руб.",
                reply_markup=channel_link_keyboard(effective_url),
            )
        else:
            await callback.message.answer(
                f"Оплата прошла. Заказ №{order_id}.\n"
                f"Остаток баланса: {balance} руб.\n\n"
                "Ссылка на этот курс ещё не добавлена. "
                f"Обратитесь в поддержку: {SUPPORT_LINK}"
            )

    await notify_admin(
        bot,
        order_id,
        callback.from_user,
        (
            f"Формат: {CATEGORIES[category_code]}\n"
            f"Экзамен: {EXAMS[exam_code]}\n"
            f"Школа: {SCHOOLS[school_code]}\n"
            f"Предмет: {subject_title}"
        ),
        price,
    )
