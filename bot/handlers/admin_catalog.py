import asyncio

from aiogram import Bot, F, Router, types
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.utils.keyboard import InlineKeyboardBuilder

from bot.config import CATEGORIES, EXAMS, MAX_TOP_UP, PAID_CATEGORIES, SCHOOLS
from bot.database import db, normalize_telegram_link, parse_course_key
from bot.keyboards import (
    admin_catalog_keyboard,
    admin_exams_keyboard,
    admin_keyboard,
    admin_schools_keyboard,
)
from bot.services import (
    auto_deliver_cheatsheet_orders,
    auto_deliver_course_orders,
    build_admin_cheats_card,
    build_admin_course_card,
    build_admin_school_view,
    category_exam_title,
    safe_edit_text,
)
from bot.states import AdminCourseEditState

admin_catalog_router = Router(name="admin_catalog")


@admin_catalog_router.message(StateFilter("*"), F.text == "Админ-панель")
async def admin_panel(message: types.Message, state: FSMContext):
    await state.clear()
    await message.answer("Панель администратора:", reply_markup=admin_keyboard())


@admin_catalog_router.callback_query(F.data == "admin:back")
async def admin_back(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    await safe_edit_text(
        callback.message,
        "Панель администратора:",
        admin_keyboard(),
    )


@admin_catalog_router.callback_query(F.data == "admin:catalog")
async def admin_catalog_menu(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    await safe_edit_text(
        callback.message,
        "Управление курсами, ценами и ссылками.\nВыберите раздел:",
        admin_catalog_keyboard(),
    )


@admin_catalog_router.callback_query(F.data.startswith("admcat:"))
async def admin_select_category(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    choice = (callback.data or "").split(":", 1)[1]

    if choice == "cheats":
        await callback.answer()
        text, kb = await build_admin_cheats_card()
        await safe_edit_text(callback.message, text, kb)
        return

    if choice == "bulk_price":
        await callback.answer()
        await state.set_state(AdminCourseEditState.waiting_for_bulk_price)
        if isinstance(callback.message, types.Message):
            await callback.message.answer(
                "Введите новую цену в рублях для ВСЕХ курсов сразу (целое число, от 0).\n"
                "Для отмены отправьте /cancel."
            )
        return

    if choice not in PAID_CATEGORIES:
        await callback.answer("Раздел не найден.", show_alert=True)
        return

    await callback.answer()
    await safe_edit_text(
        callback.message,
        f"{CATEGORIES[choice]} — выберите экзамен:",
        admin_exams_keyboard(choice),
    )


@admin_catalog_router.callback_query(F.data.startswith("admexam:"))
async def admin_select_exam(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    parts = (callback.data or "").split(":")
    if len(parts) != 3 or parts[1] not in PAID_CATEGORIES or parts[2] not in EXAMS:
        await callback.answer("Экзамен не найден.", show_alert=True)
        return

    _, category_code, exam_code = parts
    await callback.answer()
    await safe_edit_text(
        callback.message,
        f"{category_exam_title(category_code, exam_code)} — выберите школу:",
        admin_schools_keyboard(category_code, exam_code),
    )


@admin_catalog_router.callback_query(F.data.startswith("admsch:"))
async def admin_select_school(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    parts = (callback.data or "").split(":")
    if (
        len(parts) != 4
        or parts[1] not in PAID_CATEGORIES
        or parts[2] not in EXAMS
        or parts[3] not in SCHOOLS
    ):
        await callback.answer("Школа не найдена.", show_alert=True)
        return

    _, category_code, exam_code, school_code = parts
    await callback.answer()
    text, kb = await build_admin_school_view(category_code, exam_code, school_code)
    await safe_edit_text(callback.message, text, kb)


@admin_catalog_router.callback_query(F.data.startswith("admsub:"))
async def admin_select_subject(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    course_key = (callback.data or "").split(":", 1)[1]
    if not parse_course_key(course_key):
        await callback.answer("Курс не найден.", show_alert=True)
        return

    await callback.answer()
    text, kb = await build_admin_course_card(course_key)
    await safe_edit_text(callback.message, text, kb)


# -------------------- Добавление нового курса в раздел --------------------


@admin_catalog_router.callback_query(F.data.startswith("admadd:"))
async def admin_add_course_start(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    parts = (callback.data or "").split(":")
    if (
        len(parts) != 4
        or parts[1] not in PAID_CATEGORIES
        or parts[2] not in EXAMS
        or parts[3] not in SCHOOLS
    ):
        await callback.answer("Раздел не найден.", show_alert=True)
        return

    _, category_code, exam_code, school_code = parts
    await callback.answer()
    await state.update_data(
        new_category=category_code,
        new_exam=exam_code,
        new_school=school_code,
    )
    await state.set_state(AdminCourseEditState.waiting_for_new_title)

    if isinstance(callback.message, types.Message):
        await callback.message.answer(
            f"Добавление курса в раздел:\n"
            f"{category_exam_title(category_code, exam_code)} / {SCHOOLS[school_code]}\n\n"
            "Шаг 1/3. Введите название курса (например, Физика).\n"
            "Для отмены отправьте /cancel."
        )


@admin_catalog_router.message(AdminCourseEditState.waiting_for_new_title)
async def admin_add_course_title(message: types.Message, state: FSMContext):
    title = (message.text or "").strip()
    if not (1 <= len(title) <= 60):
        await message.answer(
            "Название должно быть от 1 до 60 символов. Попробуйте ещё раз или /cancel."
        )
        return

    await state.update_data(new_title=title)
    await state.set_state(AdminCourseEditState.waiting_for_new_price)
    await message.answer(
        f"Название: {title}\n\n"
        f"Шаг 2/3. Введите цену в рублях (целое число, от 0 до {MAX_TOP_UP})."
    )


@admin_catalog_router.message(AdminCourseEditState.waiting_for_new_price)
async def admin_add_course_price(message: types.Message, state: FSMContext):
    value = (message.text or "").strip()
    if not value.isdigit() or int(value) > MAX_TOP_UP:
        await message.answer(
            f"Введите целое число от 0 до {MAX_TOP_UP} или /cancel."
        )
        return

    await state.update_data(new_price=int(value))
    await state.set_state(AdminCourseEditState.waiting_for_new_url)
    await message.answer(
        "Шаг 3/3. Отправьте Telegram-ссылку на курс (https://t.me/...) "
        "или отправьте «-», чтобы добавить курс пока без ссылки."
    )


@admin_catalog_router.message(AdminCourseEditState.waiting_for_new_url)
async def admin_add_course_finish(message: types.Message, state: FSMContext):
    raw = (message.text or "").strip()
    if raw.casefold() in {"-", "пропустить", "нет"}:
        url = None
    else:
        url = normalize_telegram_link(raw)
        if not url:
            await message.answer(
                "Нужна корректная ссылка (https://t.me/...) либо отправьте «-» "
                "чтобы пропустить. Для отмены: /cancel."
            )
            return

    data = await state.get_data()
    await state.clear()

    category_code = data.get("new_category")
    exam_code = data.get("new_exam")
    school_code = data.get("new_school")
    title = data.get("new_title")
    price = data.get("new_price")

    if not all([category_code, exam_code, school_code, title]) or price is None:
        await message.answer("Данные нового курса потеряны. Попробуйте снова.")
        return

    course_key = await asyncio.to_thread(
        db.add_course,
        category_code,
        exam_code,
        school_code,
        title,
        int(price),
        url,
    )
    text, kb = await build_admin_course_card(course_key)
    await message.answer(f"✅ Курс добавлен в раздел.\n\n{text}", reply_markup=kb)


# -------------------- Редактирование и удаление курса --------------------


@admin_catalog_router.callback_query(F.data.startswith("admedit:"))
async def admin_edit_course_action(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    parts = (callback.data or "").split(":", 2)
    action = parts[1] if len(parts) >= 2 else ""

    if action == "cheats_url":
        await callback.answer()
        await state.set_state(AdminCourseEditState.waiting_for_cheats_url)
        if isinstance(callback.message, types.Message):
            await callback.message.answer(
                "Отправьте Telegram-ссылку на канал со шпаргалками "
                "(например, https://t.me/+xxxx).\nДля отмены: /cancel."
            )
        return

    if action == "del_cheats_url":
        await asyncio.to_thread(db.set_setting, "cheatsheets_url", None)
        await callback.answer("Ссылка на шпаргалки удалена.")
        text, kb = await build_admin_cheats_card()
        await safe_edit_text(callback.message, text, kb)
        return

    if len(parts) != 3 or not parse_course_key(parts[2]):
        await callback.answer("Курс не найден.", show_alert=True)
        return

    course_key = parts[2]
    parsed = parse_course_key(course_key)
    assert parsed is not None
    category_code, exam_code, school_code, _ = parsed

    if action == "delurl":
        await asyncio.to_thread(db.set_course_url, course_key, None)
        await callback.answer("Ссылка удалена.")
        text, kb = await build_admin_course_card(course_key)
        await safe_edit_text(callback.message, text, kb)
        return

    if action == "delcourse":
        course = await asyncio.to_thread(db.get_course, course_key)
        if not course:
            await callback.answer("Курс уже удалён.", show_alert=True)
            return
        await callback.answer()
        builder = InlineKeyboardBuilder()
        builder.button(
            text="✅ Да, удалить курс",
            callback_data=f"admedit:confirm_del:{course_key}",
        )
        builder.button(
            text="← Отмена",
            callback_data=f"admsub:{course_key}",
        )
        builder.adjust(1)
        await safe_edit_text(
            callback.message,
            (
                "⚠️ Подтвердите удаление курса\n\n"
                f"Раздел: {category_exam_title(category_code, exam_code)} / {SCHOOLS[school_code]}\n"
                f"Курс: {course['title']} ({course['price']} руб.)\n\n"
                "История прошлых покупок сохранится, но курс исчезнет из каталога."
            ),
            builder.as_markup(),
        )
        return

    if action == "confirm_del":
        deleted = await asyncio.to_thread(db.delete_course, course_key)
        if not deleted:
            await callback.answer("Курс уже был удалён.", show_alert=True)
        else:
            await callback.answer("Курс удалён из раздела.")
        text, kb = await build_admin_school_view(category_code, exam_code, school_code)
        await safe_edit_text(callback.message, text, kb)
        return

    if action == "url":
        await callback.answer()
        await state.update_data(edit_course_key=course_key)
        await state.set_state(AdminCourseEditState.waiting_for_url)
        if isinstance(callback.message, types.Message):
            await callback.message.answer(
                "Отправьте новую Telegram-ссылку на курс "
                "(например, https://t.me/+xxxx).\nДля отмены: /cancel."
            )
        return

    if action == "price":
        await callback.answer()
        await state.update_data(edit_course_key=course_key)
        await state.set_state(AdminCourseEditState.waiting_for_price)
        if isinstance(callback.message, types.Message):
            await callback.message.answer(
                "Введите новую цену курса в рублях (целое число, от 0).\n"
                "Для отмены: /cancel."
            )
        return

    if action == "title":
        await callback.answer()
        await state.update_data(edit_course_key=course_key)
        await state.set_state(AdminCourseEditState.waiting_for_title)
        if isinstance(callback.message, types.Message):
            await callback.message.answer(
                "Введите новое название курса (от 1 до 60 символов).\n"
                "Для отмены: /cancel."
            )
        return

    await callback.answer("Неизвестное действие.", show_alert=True)


@admin_catalog_router.message(AdminCourseEditState.waiting_for_url)
async def admin_save_course_url(
    message: types.Message, state: FSMContext, bot: Bot
):
    url = normalize_telegram_link(message.text)
    if not url:
        await message.answer(
            "Нужна корректная Telegram-ссылка, начинающаяся с https://t.me/ "
            "(или t.me/). Попробуйте ещё раз или отправьте /cancel."
        )
        return

    data = await state.get_data()
    course_key = data.get("edit_course_key")
    await state.clear()

    if not course_key or not parse_course_key(course_key):
        await message.answer("Данные курса потеряны. Откройте каталог заново.")
        return

    updated = await asyncio.to_thread(db.set_course_url, course_key, url)
    if not updated:
        await message.answer("Курс не найден (возможно, был удалён).")
        return

    delivered_count = await auto_deliver_course_orders(bot, course_key, url)
    text, kb = await build_admin_course_card(course_key)
    extra = (
        f"\n📬 Автоматически выдано ожидающим покупателям: {delivered_count}."
        if delivered_count
        else ""
    )
    await message.answer(f"✅ Ссылка сохранена.{extra}\n\n{text}", reply_markup=kb)


@admin_catalog_router.message(AdminCourseEditState.waiting_for_price)
async def admin_save_course_price(message: types.Message, state: FSMContext):
    value = (message.text or "").strip()
    if not value.isdigit() or int(value) > MAX_TOP_UP:
        await message.answer(
            f"Введите целое число от 0 до {MAX_TOP_UP} или отправьте /cancel."
        )
        return

    price = int(value)
    data = await state.get_data()
    course_key = data.get("edit_course_key")
    await state.clear()

    if not course_key or not parse_course_key(course_key):
        await message.answer("Данные курса потеряны. Откройте каталог заново.")
        return

    updated = await asyncio.to_thread(db.set_course_price, course_key, price)
    if not updated:
        await message.answer("Курс не найден (возможно, был удалён).")
        return

    text, kb = await build_admin_course_card(course_key)
    await message.answer(f"✅ Цена обновлена.\n\n{text}", reply_markup=kb)


@admin_catalog_router.message(AdminCourseEditState.waiting_for_title)
async def admin_save_course_title(message: types.Message, state: FSMContext):
    title = (message.text or "").strip()
    if not (1 <= len(title) <= 60):
        await message.answer(
            "Название должно быть от 1 до 60 символов. Попробуйте ещё раз или /cancel."
        )
        return

    data = await state.get_data()
    course_key = data.get("edit_course_key")
    await state.clear()

    if not course_key or not parse_course_key(course_key):
        await message.answer("Данные курса потеряны. Откройте каталог заново.")
        return

    updated = await asyncio.to_thread(db.set_course_title, course_key, title)
    if not updated:
        await message.answer("Курс не найден (возможно, был удалён).")
        return

    text, kb = await build_admin_course_card(course_key)
    await message.answer(f"✅ Название обновлено.\n\n{text}", reply_markup=kb)


@admin_catalog_router.message(AdminCourseEditState.waiting_for_cheats_url)
async def admin_save_cheats_url(
    message: types.Message, state: FSMContext, bot: Bot
):
    url = normalize_telegram_link(message.text)
    if not url:
        await message.answer(
            "Нужна корректная Telegram-ссылка, начинающаяся с https://t.me/ "
            "(или t.me/). Попробуйте ещё раз или отправьте /cancel."
        )
        return

    await state.clear()
    await asyncio.to_thread(db.set_setting, "cheatsheets_url", url)
    delivered_count = await auto_deliver_cheatsheet_orders(bot, url)
    text, kb = await build_admin_cheats_card()
    extra = (
        f"\n📬 Автоматически выдано ожидающим: {delivered_count}."
        if delivered_count
        else ""
    )
    await message.answer(f"✅ Ссылка сохранена.{extra}\n\n{text}", reply_markup=kb)


@admin_catalog_router.message(AdminCourseEditState.waiting_for_bulk_price)
async def admin_save_bulk_price(message: types.Message, state: FSMContext):
    value = (message.text or "").strip()
    if not value.isdigit() or int(value) > MAX_TOP_UP:
        await message.answer(
            f"Введите целое число от 0 до {MAX_TOP_UP} или отправьте /cancel."
        )
        return

    price = int(value)
    await state.clear()
    updated = await asyncio.to_thread(db.set_all_courses_price, price)
    await message.answer(
        f"✅ Цена {price} руб. установлена для всех курсов ({updated} шт.).",
        reply_markup=admin_catalog_keyboard(),
    )
