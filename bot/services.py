import asyncio
import logging
from pathlib import Path
import sqlite3
from typing import Optional

from aiogram import Bot, types
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramRetryAfter,
)
from aiogram.types import FSInputFile
from aiogram.utils.keyboard import InlineKeyboardBuilder

from bot.config import (
    ADMIN_ID,
    BANNER_TRANSITION_DELAY,
    CATEGORIES,
    DEFAULT_SUBJECTS,
    EXAMS,
    SCHOOLS,
)
from bot.database import db, normalize_telegram_link, parse_course_key
from bot.keyboards import (
    admin_catalog_keyboard,
    admin_subjects_keyboard,
    channel_link_keyboard,
)

logger = logging.getLogger(__name__)

_bot_username: str = "your_bot"
_banner_cache: dict[Path, tuple[float, str]] = {}
broadcast_lock = asyncio.Lock()


def set_bot_username(username: Optional[str]) -> None:
    global _bot_username
    _bot_username = username or "your_bot"


def get_bot_username() -> str:
    return _bot_username


async def safe_edit_text(message, text: str, reply_markup=None) -> None:
    if message is None or not hasattr(message, "edit_text"):
        return
    try:
        await message.edit_text(text, reply_markup=reply_markup)
    except TelegramBadRequest as error:
        if "message is not modified" not in str(error).lower():
            logger.warning("Не удалось изменить сообщение: %s", error)


async def send_banner(
    message: types.Message,
    image_path: Path,
    caption: str,
    reply_markup=None,
) -> None:
    """Отправляет баннер с кэшированием file_id и откатом на текст при ошибке."""
    if image_path.is_file():
        try:
            mtime = image_path.stat().st_mtime
            cached = _banner_cache.get(image_path)
            if cached and cached[0] == mtime:
                try:
                    await message.answer_photo(
                        photo=cached[1],
                        caption=caption,
                        reply_markup=reply_markup,
                    )
                    return
                except TelegramAPIError:
                    _banner_cache.pop(image_path, None)

            sent = await message.answer_photo(
                photo=FSInputFile(image_path),
                caption=caption,
                reply_markup=reply_markup,
            )
            if sent.photo:
                _banner_cache[image_path] = (mtime, sent.photo[-1].file_id)
            return
        except (OSError, TelegramAPIError) as error:
            logger.warning("Не удалось отправить баннер %s: %s", image_path, error)

    await message.answer(caption, reply_markup=reply_markup)


async def send_callback_banner(
    callback: types.CallbackQuery,
    image_path: Path,
    caption: str,
    reply_markup=None,
) -> None:
    """Заменяет старый экран каталога новым сообщением с баннером и плавной паузой."""
    if not isinstance(callback.message, types.Message):
        return
    try:
        await callback.message.delete()
    except TelegramAPIError:
        pass
    if BANNER_TRANSITION_DELAY > 0:
        await asyncio.sleep(BANNER_TRANSITION_DELAY)
    await send_banner(callback.message, image_path, caption, reply_markup)


def format_user_label(user_id: int, username: Optional[str]) -> str:
    return f"@{username}" if username else f"ID {user_id}"


def category_exam_title(category_code: str, exam_code: str) -> str:
    exam_name = EXAMS.get(exam_code, "—")
    if category_code == "intens":
        return f"Интенсивные курсы — {exam_name}"
    return f"Полугодовой курс — {exam_name}"


def resolve_subject_title(row: sqlite3.Row) -> str:
    saved = row["subject_title"] if "subject_title" in row.keys() else ""
    if saved:
        return str(saved)
    code = str(row["subject_code"])
    return DEFAULT_SUBJECTS.get(code, code)


def status_text(status: str, price: int) -> str:
    if status == "delivered":
        return "ссылка выдана"
    if price == 0:
        return "ссылка ещё не настроена"
    return "оплачен, ожидает выдачи"


def format_order(row: sqlite3.Row) -> str:
    if row["product_type"] == "cheatsheet":
        description = "Шпаргалки [Бесплатно]"
    else:
        description = (
            f"Формат: {CATEGORIES.get(row['category_code'], '—')}\n"
            f"Экзамен: {EXAMS.get(row['exam_code'], '—')}\n"
            f"Школа: {SCHOOLS.get(row['school_code'], '—')}\n"
            f"Предмет: {resolve_subject_title(row)}"
        )

    lines = [
        f"Заказ №{row['id']}",
        description,
        f"Цена: {row['price']} руб.",
        f"Статус: {status_text(row['status'], row['price'])}",
    ]
    if row["access_url"]:
        lines.append(f"Ссылка: {row['access_url']}")
    lines.append(f"Дата: {row['purchased_at']}")
    return "\n".join(lines)


def join_blocks_safely(header: str, blocks: list[str], limit: int = 4000) -> str:
    result = header
    for block in blocks:
        addition = f"\n\n{block}"
        if len(result) + len(addition) > limit:
            result += "\n\n...показана часть записей."
            break
        result += addition
    return result


async def notify_admin(
    bot: Bot, order_id: int, user: types.User, description: str, price: int
) -> None:
    try:
        await bot.send_message(
            ADMIN_ID,
            (
                f"Новый заказ №{order_id}\n\n"
                f"Пользователь: {user.id}\n"
                f"Username: {format_user_label(user.id, user.username)}\n"
                f"{description}\n"
                f"Цена: {price} руб."
            ),
        )
    except TelegramAPIError as error:
        logger.warning("Не удалось уведомить администратора: %s", error)


async def notify_admin_new_user(bot: Bot, user: types.User) -> None:
    try:
        await bot.send_message(
            ADMIN_ID,
            (
                "👤 Новый пользователь запустил бота и подтвердил подписку.\n\n"
                f"Имя: {user.full_name or 'без имени'}\n"
                f"Контакт: {format_user_label(user.id, user.username)}\n"
                f"Telegram ID: {user.id}"
            ),
        )
    except TelegramAPIError as error:
        logger.warning("Не удалось уведомить администратора о новом юзере: %s", error)


def welcome_text(first_name: Optional[str]) -> str:
    name = (first_name or "").strip()
    greeting = f"👋 Добро пожаловать, {name}!" if name else "👋 Добро пожаловать!"
    return (
        f"{greeting}\n\n"
        "Выберите курс, экзамен, школу и предмет.\n\n"
        "Почему выбирают нас:\n"
        "💸 Заметная разница в цене по сравнению с полной стоимостью курса.\n"
        "⚡ Быстрая выдача ссылок на материалы после оформления заказа.\n"
        "📚 Домашние работы, конспекты и скрипты собраны в одном месте.\n"
        "🎁 Доступны промокоды и бонусы за приглашения.\n"
        "💬 Поддержка поможет с вопросами по заказу.\n\n"
        "Нажмите «Курсы», чтобы открыть каталог."
    )


def profile_text(user_id: int, balance: int, referrals: int) -> str:
    return (
        "Личный кабинет\n\n"
        f"Ваш ID: {user_id}\n"
        f"Баланс: {balance} руб.\n"
        f"Приглашено пользователей: {referrals}"
    )


async def build_admin_school_view(
    category_code: str, exam_code: str, school_code: str
) -> tuple[str, types.InlineKeyboardMarkup]:
    courses = await asyncio.to_thread(
        db.get_courses_for_school, category_code, exam_code, school_code
    )
    if courses:
        hint = "🔗 — ссылка задана, ⚪ — ссылка отсутствует.\nВыберите предмет:"
    else:
        hint = "В этом разделе пока нет курсов. Нажмите кнопку ниже, чтобы добавить."

    text = (
        f"{category_exam_title(category_code, exam_code)}\n"
        f"Школа: {SCHOOLS[school_code]}\n\n"
        f"{hint}"
    )
    kb = admin_subjects_keyboard(category_code, exam_code, school_code, courses)
    return text, kb


async def build_admin_course_card(
    course_key: str,
) -> tuple[str, types.InlineKeyboardMarkup]:
    parsed = parse_course_key(course_key)
    course = await asyncio.to_thread(db.get_course, course_key)
    if not parsed or not course:
        return "Курс не найден или уже удалён.", admin_catalog_keyboard()

    category_code, exam_code, school_code, _ = parsed

    text = (
        "Редактирование курса\n\n"
        f"Формат: {CATEGORIES[category_code]}\n"
        f"Экзамен: {EXAMS[exam_code]}\n"
        f"Школа: {SCHOOLS[school_code]}\n"
        f"Предмет: {course['title']}\n\n"
        f"Цена: {course['price']} руб.\n"
        f"Ссылка: {course['access_url'] or 'не задана'}"
    )

    builder = InlineKeyboardBuilder()
    builder.button(
        text="🔗 Изменить ссылку",
        callback_data=f"admedit:url:{course_key}",
    )
    if course["access_url"]:
        builder.button(
            text="🗑 Удалить ссылку",
            callback_data=f"admedit:delurl:{course_key}",
        )
    builder.button(
        text="💰 Изменить цену",
        callback_data=f"admedit:price:{course_key}",
    )
    builder.button(
        text="✏️ Изменить название",
        callback_data=f"admedit:title:{course_key}",
    )
    builder.button(
        text="❌ Удалить курс",
        callback_data=f"admedit:delcourse:{course_key}",
    )
    builder.button(
        text="← К предметам",
        callback_data=f"admsch:{category_code}:{exam_code}:{school_code}",
    )
    builder.adjust(1)
    return text, builder.as_markup()


async def build_admin_cheats_card() -> tuple[str, types.InlineKeyboardMarkup]:
    raw_url = await asyncio.to_thread(db.get_setting, "cheatsheets_url")
    url = normalize_telegram_link(raw_url)

    text = (
        "Шпаргалки [Бесплатно]\n\n"
        f"Текущая ссылка: {url or 'не задана'}"
    )

    builder = InlineKeyboardBuilder()
    builder.button(text="🔗 Изменить ссылку", callback_data="admedit:cheats_url")
    if url:
        builder.button(text="🗑 Удалить ссылку", callback_data="admedit:del_cheats_url")
    builder.button(text="← К управлению каталогом", callback_data="admin:catalog")
    builder.adjust(1)
    return text, builder.as_markup()


async def _safe_send_with_retry(
    bot: Bot, user_id: int, text: str, reply_markup=None
) -> bool:
    try:
        await bot.send_message(user_id, text, reply_markup=reply_markup)
        return True
    except TelegramRetryAfter as error:
        await asyncio.sleep(error.retry_after)
        try:
            await bot.send_message(user_id, text, reply_markup=reply_markup)
            return True
        except TelegramAPIError as retry_err:
            logger.info("Не удалось отправить сообщение юзеру %s: %s", user_id, retry_err)
            return False
    except TelegramAPIError as error:
        logger.info("Не удалось отправить сообщение юзеру %s: %s", user_id, error)
        return False


async def auto_deliver_course_orders(
    bot: Bot, course_key: str, access_url: str
) -> int:
    """Рассылает ссылку покупателям с ожидающими заказами при привязке ссылки."""
    pending = await asyncio.to_thread(
        db.deliver_pending_for_course, course_key, access_url
    )
    if not pending:
        return 0

    parsed = parse_course_key(course_key)
    delivered_count = 0
    markup = channel_link_keyboard(access_url)
    for order_id, user_id, title in pending:
        header = f"Заказ №{order_id} выполнен! Ссылка на курс «{title}» готова."
        if parsed:
            cat, exam, school, _ = parsed
            header = (
                f"Заказ №{order_id} выполнен!\n"
                f"{CATEGORIES[cat]} / {EXAMS[exam]} / {SCHOOLS[school]} / {title}"
            )
        if await _safe_send_with_retry(bot, user_id, header, reply_markup=markup):
            delivered_count += 1
        await asyncio.sleep(0.05)
    return delivered_count


async def auto_deliver_cheatsheet_orders(bot: Bot, access_url: str) -> int:
    pending = await asyncio.to_thread(db.deliver_pending_cheatsheets, access_url)
    if not pending:
        return 0

    delivered_count = 0
    markup = channel_link_keyboard(access_url)
    for order_id, user_id in pending:
        text = f"Ссылка на «Шпаргалки [Бесплатно]» (заказ №{order_id}) добавлена!"
        if await _safe_send_with_retry(bot, user_id, text, reply_markup=markup):
            delivered_count += 1
        await asyncio.sleep(0.05)
    return delivered_count
