import asyncio
from collections import deque
import logging
import time
from typing import Optional

from aiogram import BaseMiddleware, Bot, types
from aiogram.exceptions import TelegramAPIError

from bot.config import ADMIN_ID, SUBSCRIPTION_CACHE_TTL, SUBSCRIPTION_CHANNEL_ID
from bot.database import db
from bot.keyboards import subscription_keyboard

logger = logging.getLogger(__name__)


async def check_channel_subscription(bot: Bot, user_id: int) -> Optional[bool]:
    """True — подписан, False — не подписан, None — проверка недоступна."""
    try:
        member = await bot.get_chat_member(
            chat_id=SUBSCRIPTION_CHANNEL_ID,
            user_id=user_id,
        )
    except TelegramAPIError as error:
        logger.warning("Не удалось проверить подписку %s: %s", user_id, error)
        return None

    status = getattr(member.status, "value", member.status)
    if status in {"member", "administrator", "creator"}:
        return True
    if status == "restricted":
        return bool(getattr(member, "is_member", False))
    return False


async def send_subscription_gate(
    message: types.Message,
    referrer_id: Optional[int] = None,
    check_unavailable: bool = False,
) -> None:
    if check_unavailable:
        text = (
            "Сейчас не удалось проверить подписку. Попробуйте ещё раз "
            "через минуту. Если ошибка повторяется, сообщите администратору."
        )
    else:
        text = (
            "🔐 Чтобы пользоваться ботом, подпишитесь на основной канал "
            "и нажмите «Проверить подписку».\n\n"
            "Если вы отпишетесь, доступ к разделам бота будет закрыт."
        )
    await message.answer(text, reply_markup=subscription_keyboard(referrer_id))


class AntiSpamMiddleware(BaseMiddleware):
    """Адаптивный антиспам: пропускает быструю навигацию, но режет флуд и повторы."""

    GENERAL_WINDOW = 3.0
    GENERAL_MAX_EVENTS = 8
    SAME_WINDOW = 2.5
    SAME_MAX_REPEATS = 4
    SPAM_RESET_AFTER = 600.0
    CLEANUP_INTERVAL = 300.0
    FROZEN_TEXT = "Действия временно ограничены. Подождите несколько секунд."

    def __init__(self) -> None:
        self._attempts: dict[int, deque[float]] = {}
        self._same_attempts: dict[int, tuple[str, deque[float]]] = {}
        self._blocked_until: dict[int, float] = {}
        self._violations: dict[int, int] = {}
        self._last_violation: dict[int, float] = {}
        self._last_cleanup: float = time.monotonic()

    def _cleanup_stale(self, now: float) -> None:
        if now - self._last_cleanup < self.CLEANUP_INTERVAL:
            return
        self._last_cleanup = now

        for uid in [u for u, until in self._blocked_until.items() if until <= now]:
            del self._blocked_until[uid]

        for uid in [
            u for u, last in self._last_violation.items() if now - last > self.SPAM_RESET_AFTER
        ]:
            self._last_violation.pop(uid, None)
            self._violations.pop(uid, None)

        for uid in [
            u for u, q in self._attempts.items() if not q or now - q[-1] > self.GENERAL_WINDOW
        ]:
            self._attempts.pop(uid, None)

        for uid in [
            u
            for u, (_, q) in self._same_attempts.items()
            if not q or now - q[-1] > self.SAME_WINDOW
        ]:
            self._same_attempts.pop(uid, None)

    @staticmethod
    def _event_signature(event: types.TelegramObject) -> str:
        if isinstance(event, types.CallbackQuery):
            return f"cb:{event.data or ''}"
        if isinstance(event, types.Message):
            return f"msg:{event.text or event.content_type}"
        return "other"

    async def __call__(self, handler, event, data):
        user = getattr(event, "from_user", None)
        if user is None or user.id == ADMIN_ID:
            return await handler(event, data)

        now = time.monotonic()
        self._cleanup_stale(now)

        if self._blocked_until.get(user.id, 0.0) > now:
            if isinstance(event, types.CallbackQuery):
                try:
                    await event.answer(self.FROZEN_TEXT, show_alert=True)
                except TelegramAPIError:
                    pass
            return None

        if now - self._last_violation.get(user.id, 0.0) > self.SPAM_RESET_AFTER:
            self._violations.pop(user.id, None)
            self._last_violation.pop(user.id, None)

        attempts = self._attempts.setdefault(user.id, deque())
        cutoff_general = now - self.GENERAL_WINDOW
        while attempts and attempts[0] <= cutoff_general:
            attempts.popleft()
        attempts.append(now)

        signature = self._event_signature(event)
        prev_sig, same_queue = self._same_attempts.get(user.id, ("", deque()))
        if prev_sig != signature:
            same_queue = deque()
        cutoff_same = now - self.SAME_WINDOW
        while same_queue and same_queue[0] <= cutoff_same:
            same_queue.popleft()
        same_queue.append(now)
        self._same_attempts[user.id] = (signature, same_queue)

        if (
            len(attempts) >= self.GENERAL_MAX_EVENTS
            or len(same_queue) >= self.SAME_MAX_REPEATS
        ):
            violation_count = self._violations.get(user.id, 0) + 1
            self._violations[user.id] = violation_count
            self._last_violation[user.id] = now

            if violation_count <= 3:
                freeze_seconds = 3.0
            elif violation_count == 4:
                freeze_seconds = 30.0
            else:
                freeze_seconds = 60.0

            self._attempts.pop(user.id, None)
            self._same_attempts.pop(user.id, None)
            self._blocked_until[user.id] = now + freeze_seconds

            warning_text = (
                "⚠️ Зафиксирована слишком высокая частота действий.\n\n"
                f"Нарушение №{violation_count}. "
                f"Действия ограничены на {int(freeze_seconds)} сек."
            )

            if isinstance(event, types.CallbackQuery):
                try:
                    await event.answer("Антиспам активирован.", show_alert=True)
                except TelegramAPIError:
                    pass
                if isinstance(event.message, types.Message):
                    try:
                        await event.message.answer(warning_text)
                    except TelegramAPIError:
                        pass
            elif isinstance(event, types.Message):
                try:
                    await event.answer(warning_text)
                except TelegramAPIError:
                    pass
            return None

        return await handler(event, data)


class SubscriptionMiddleware(BaseMiddleware):
    """Проверяет подписку с кэшем TTL и синхронизирует username без потери новичков."""

    CLEANUP_INTERVAL = 300.0
    MAX_KNOWN_USERNAMES = 50_000

    def __init__(self, cache_ttl: float = SUBSCRIPTION_CACHE_TTL) -> None:
        self._cache_ttl = cache_ttl
        self._sub_cache: dict[int, tuple[bool, float]] = {}
        self._known_usernames: dict[int, Optional[str]] = {}
        self._last_cleanup: float = time.monotonic()

    def _cleanup_stale(self, now: float) -> None:
        if now - self._last_cleanup < self.CLEANUP_INTERVAL:
            return
        self._last_cleanup = now

        for uid in [u for u, (_, exp) in self._sub_cache.items() if exp <= now]:
            self._sub_cache.pop(uid, None)

        if len(self._known_usernames) > self.MAX_KNOWN_USERNAMES:
            self._known_usernames.clear()

    def set_cached(self, user_id: int, is_subscribed: bool) -> None:
        if self._cache_ttl > 0:
            self._sub_cache[user_id] = (is_subscribed, time.monotonic() + self._cache_ttl)

    def invalidate(self, user_id: int) -> None:
        self._sub_cache.pop(user_id, None)

    def mark_username_known(self, user_id: int, username: Optional[str]) -> None:
        self._known_usernames[user_id] = username.lstrip("@").lower() if username else None

    async def __call__(self, handler, event, data):
        user = getattr(event, "from_user", None)
        if user is None or user.id == ADMIN_ID:
            return await handler(event, data)

        now = time.monotonic()
        self._cleanup_stale(now)

        normalized_username = user.username.lower() if user.username else None
        if (
            user.id not in self._known_usernames
            or self._known_usernames[user.id] != normalized_username
        ):
            updated = await asyncio.to_thread(
                db.update_username, user.id, normalized_username
            )
            if updated:
                self._known_usernames[user.id] = normalized_username

        is_start = (
            isinstance(event, types.Message)
            and bool(event.text)
            and event.text.split(maxsplit=1)[0].split("@", 1)[0] == "/start"
        )
        is_subscription_check = (
            isinstance(event, types.CallbackQuery)
            and (event.data or "").startswith("check_subscription")
        )
        if is_start or is_subscription_check:
            return await handler(event, data)

        cached = self._sub_cache.get(user.id)
        if cached and cached[1] > now and cached[0] is True:
            return await handler(event, data)

        bot: Bot = data["bot"]
        subscribed = await check_channel_subscription(bot, user.id)
        if subscribed is True:
            self.set_cached(user.id, True)
            return await handler(event, data)

        self.invalidate(user.id)

        if isinstance(event, types.Message):
            await send_subscription_gate(
                event, check_unavailable=subscribed is None
            )
        elif isinstance(event, types.CallbackQuery):
            answer = (
                "Не удалось проверить подписку. Попробуйте позже."
                if subscribed is None
                else "Подпишитесь на основной канал, чтобы продолжить."
            )
            await event.answer(answer, show_alert=True)
            if isinstance(event.message, types.Message):
                await send_subscription_gate(
                    event.message, check_unavailable=subscribed is None
                )
        return None


antispam_middleware = AntiSpamMiddleware()
subscription_middleware = SubscriptionMiddleware()
