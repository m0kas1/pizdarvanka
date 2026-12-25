from typing import Optional

from aiogram.utils.keyboard import InlineKeyboardBuilder, ReplyKeyboardBuilder

from bot.config import (
    ADMIN_ID,
    CATEGORIES,
    EXAMS,
    REVIEWS_LINK,
    SCHOOLS,
    SUBSCRIPTION_CHANNEL_URL,
    SUPPORT_LINK,
)
from bot.database import parse_course_key


def subscription_keyboard(referrer_id: Optional[int] = None):
    builder = InlineKeyboardBuilder()
    builder.button(text="📢 Основной канал", url=SUBSCRIPTION_CHANNEL_URL)
    callback_data = (
        f"check_subscription:{referrer_id}"
        if referrer_id
        else "check_subscription"
    )
    builder.button(text="✅ Проверить подписку", callback_data=callback_data)
    builder.adjust(1)
    return builder.as_markup()


def main_menu(user_id: int):
    builder = ReplyKeyboardBuilder()
    builder.button(text="Курсы")
    builder.button(text="Пополнить баланс")
    builder.button(text="Личный кабинет")
    builder.button(text="О нас")
    if user_id == ADMIN_ID:
        builder.button(text="Админ-панель")
    builder.adjust(2, 2, 1)
    return builder.as_markup(resize_keyboard=True)


def categories_keyboard():
    builder = InlineKeyboardBuilder()
    for code, title in CATEGORIES.items():
        builder.button(text=title, callback_data=f"category:{code}")
    builder.button(text="← Назад в меню", callback_data="back:menu")
    builder.adjust(1)
    return builder.as_markup()


def exams_keyboard(category_code: str):
    builder = InlineKeyboardBuilder()
    for exam_code, exam_name in EXAMS.items():
        builder.button(
            text=exam_name,
            callback_data=f"exam:{category_code}:{exam_code}",
        )
    builder.button(text="← Назад", callback_data="back:categories")
    builder.adjust(1)
    return builder.as_markup()


def schools_keyboard(category_code: str, exam_code: str):
    builder = InlineKeyboardBuilder()
    for school_code, school_name in SCHOOLS.items():
        builder.button(
            text=school_name,
            callback_data=f"school:{category_code}:{exam_code}:{school_code}",
        )
    builder.button(text="← Назад", callback_data=f"category:{category_code}")
    builder.adjust(1)
    return builder.as_markup()


def subjects_keyboard(
    category_code: str,
    exam_code: str,
    courses: list[dict],
    owned_keys: Optional[set[str]] = None,
):
    owned = owned_keys or set()
    builder = InlineKeyboardBuilder()
    for course in courses:
        if course["course_key"] in owned:
            label = f"✅ {course['title']} — Куплено"
        else:
            price = course["price"]
            price_label = "Бесплатно" if price == 0 else f"{price} руб."
            label = f"{course['title']} — {price_label}"
        builder.button(
            text=label,
            callback_data=f"preview:{course['course_key']}",
        )
    builder.button(
        text="← Назад",
        callback_data=f"exam:{category_code}:{exam_code}",
    )
    builder.adjust(1)
    return builder.as_markup()


def confirm_purchase_keyboard(course_key: str, price: int):
    parsed = parse_course_key(course_key)
    builder = InlineKeyboardBuilder()
    price_label = "бесплатно" if price == 0 else f"{price} руб."
    builder.button(
        text=f"✅ Подтвердить покупку ({price_label})",
        callback_data=f"buy:{course_key}",
    )
    if parsed:
        category_code, exam_code, school_code, _ = parsed
        builder.button(
            text="← Выбрать другой предмет",
            callback_data=f"school:{category_code}:{exam_code}:{school_code}",
        )
    builder.adjust(1)
    return builder.as_markup()


def owned_course_keyboard(course_key: str, access_url: Optional[str]):
    parsed = parse_course_key(course_key)
    builder = InlineKeyboardBuilder()
    if access_url:
        builder.button(text="Открыть канал с материалами", url=access_url)
    if parsed:
        category_code, exam_code, school_code, _ = parsed
        builder.button(
            text="← Выбрать другой предмет",
            callback_data=f"school:{category_code}:{exam_code}:{school_code}",
        )
    builder.adjust(1)
    return builder.as_markup()


def channel_link_keyboard(url: str, back_callback: Optional[str] = None):
    builder = InlineKeyboardBuilder()
    builder.button(text="Открыть канал с материалами", url=url)
    if back_callback:
        builder.button(text="← Назад к категориям", callback_data=back_callback)
    builder.adjust(1)
    return builder.as_markup()


def profile_keyboard():
    builder = InlineKeyboardBuilder()
    builder.button(text="📚 Мои курсы", callback_data="my_courses")
    builder.button(text="История покупок", callback_data="history")
    builder.button(text="Активировать промокод", callback_data="enter_promo")
    builder.button(text="Реферальная система", callback_data="referrals")
    builder.button(text="Пополнить баланс", callback_data="topup")
    builder.adjust(1)
    return builder.as_markup()


def back_profile_keyboard():
    builder = InlineKeyboardBuilder()
    builder.button(text="← Назад в личный кабинет", callback_data="back:profile")
    return builder.as_markup()


def about_keyboard():
    builder = InlineKeyboardBuilder()
    builder.button(text="Отзывы", url=REVIEWS_LINK)
    builder.button(text="Связаться с поддержкой", url=SUPPORT_LINK)
    builder.adjust(1)
    return builder.as_markup()


def admin_keyboard():
    builder = InlineKeyboardBuilder()
    builder.button(text="📚 Курсы, цены и ссылки", callback_data="admin:catalog")
    builder.button(text="Начислить баланс", callback_data="admin:balance")
    builder.button(text="Списать баланс", callback_data="admin:debit")
    builder.button(text="Создать промокод", callback_data="admin:promo")
    builder.button(text="Статистика", callback_data="admin:stats")
    builder.button(text="Сбросить статистику", callback_data="admin:reset_stats")
    builder.button(text="Заказы к выдаче", callback_data="admin:pending")
    builder.button(text="Рассылка", callback_data="admin:broadcast")
    builder.adjust(1)
    return builder.as_markup()


def admin_back_keyboard():
    builder = InlineKeyboardBuilder()
    builder.button(text="← В админ-панель", callback_data="admin:back")
    return builder.as_markup()


def admin_catalog_keyboard():
    builder = InlineKeyboardBuilder()
    builder.button(text="Полугодовой курс", callback_data="admcat:semi")
    builder.button(text="Интенсивные курсы", callback_data="admcat:intens")
    builder.button(text="Ссылка на шпаргалки", callback_data="admcat:cheats")
    builder.button(
        text="💰 Общая цена на все курсы",
        callback_data="admcat:bulk_price",
    )
    builder.button(text="← В админ-панель", callback_data="admin:back")
    builder.adjust(1)
    return builder.as_markup()


def admin_exams_keyboard(category_code: str):
    builder = InlineKeyboardBuilder()
    for exam_code, exam_name in EXAMS.items():
        builder.button(
            text=exam_name,
            callback_data=f"admexam:{category_code}:{exam_code}",
        )
    builder.button(text="← К управлению каталогом", callback_data="admin:catalog")
    builder.adjust(1)
    return builder.as_markup()


def admin_schools_keyboard(category_code: str, exam_code: str):
    builder = InlineKeyboardBuilder()
    for school_code, school_name in SCHOOLS.items():
        builder.button(
            text=school_name,
            callback_data=f"admsch:{category_code}:{exam_code}:{school_code}",
        )
    builder.button(text="← К экзаменам", callback_data=f"admcat:{category_code}")
    builder.adjust(1)
    return builder.as_markup()


def admin_subjects_keyboard(
    category_code: str,
    exam_code: str,
    school_code: str,
    courses: list[dict],
):
    builder = InlineKeyboardBuilder()
    for course in courses:
        icon = "🔗" if course["access_url"] else "⚪"
        builder.button(
            text=f"{icon} {course['title']} — {course['price']} руб.",
            callback_data=f"admsub:{course['course_key']}",
        )
    builder.button(
        text="➕ Добавить курс в этот раздел",
        callback_data=f"admadd:{category_code}:{exam_code}:{school_code}",
    )
    builder.button(
        text="← К школам",
        callback_data=f"admexam:{category_code}:{exam_code}",
    )
    builder.adjust(1)
    return builder.as_markup()
