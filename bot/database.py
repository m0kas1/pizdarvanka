from contextlib import contextmanager
import logging
from pathlib import Path
import re
import secrets
import sqlite3
from typing import Iterator, Optional

from bot.config import (
    CHEATSHEETS_CHANNEL_URL,
    COURSE_LINKS,
    DB_NAME,
    DEFAULT_COURSE_PRICE,
    DEFAULT_SUBJECTS,
    EXAMS,
    PAID_CATEGORIES,
    REFERRAL_BONUS,
    SCHOOLS,
    SUBJECT_ORDER,
)

logger = logging.getLogger(__name__)


def course_link_key(
    category_code: str, exam_code: str, school_code: str, subject_code: str
) -> str:
    return f"{category_code}:{exam_code}:{school_code}:{subject_code}"


def parse_course_key(course_key: str) -> Optional[tuple[str, str, str, str]]:
    parts = course_key.split(":")
    if len(parts) != 4:
        return None
    category_code, exam_code, school_code, subject_code = parts
    if (
        category_code not in PAID_CATEGORIES
        or exam_code not in EXAMS
        or school_code not in SCHOOLS
        or not re.fullmatch(r"[a-zA-Z0-9_]{1,16}", subject_code)
    ):
        return None
    return category_code, exam_code, school_code, subject_code


def normalize_telegram_link(url: Optional[str]) -> Optional[str]:
    """Приводит ссылку к виду https://t.me/... или возвращает None."""
    if not url:
        return None
    cleaned = url.strip()
    if cleaned.startswith("http://t.me/"):
        cleaned = "https://" + cleaned[len("http://"):]
    elif cleaned.startswith("t.me/"):
        cleaned = "https://" + cleaned
    if cleaned.startswith("https://t.me/") and len(cleaned) > len("https://t.me/"):
        return cleaned
    return None


class Database:
    """Работа с пользователями, каталогом, балансами, промокодами и заказами."""

    def __init__(self, path: str):
        self.path = path

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path, timeout=15)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA busy_timeout = 15000")
            connection.execute("PRAGMA synchronous = NORMAL")
            yield connection
        except Exception:
            if connection.in_transaction:
                connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def ensure_column(
        connection: sqlite3.Connection,
        table_name: str,
        column_name: str,
        definition: str,
    ) -> None:
        columns = connection.execute(f"PRAGMA table_info({table_name})").fetchall()
        existing = {row["name"] for row in columns}
        if column_name not in existing:
            connection.execute(
                f"ALTER TABLE {table_name} ADD COLUMN {column_name} {definition}"
            )

    def init(self) -> None:
        Path(self.path).resolve().parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    user_id INTEGER PRIMARY KEY,
                    username TEXT,
                    balance INTEGER NOT NULL DEFAULT 0,
                    referrals INTEGER NOT NULL DEFAULT 0,
                    referred_by INTEGER,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS promocodes (
                    code TEXT PRIMARY KEY,
                    amount INTEGER NOT NULL CHECK(amount > 0),
                    max_uses INTEGER,
                    uses INTEGER NOT NULL DEFAULT 0,
                    active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS promo_redemptions (
                    user_id INTEGER NOT NULL,
                    code TEXT NOT NULL,
                    redeemed_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (user_id, code)
                );

                CREATE TABLE IF NOT EXISTS purchases (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    category_code TEXT NOT NULL,
                    exam_code TEXT NOT NULL DEFAULT '',
                    product_type TEXT NOT NULL DEFAULT 'course',
                    school_code TEXT NOT NULL,
                    subject_code TEXT NOT NULL,
                    subject_title TEXT NOT NULL DEFAULT '',
                    price INTEGER NOT NULL,
                    callback_id TEXT,
                    access_url TEXT,
                    status TEXT NOT NULL DEFAULT 'paid',
                    purchased_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    delivered_at TEXT
                );

                CREATE TABLE IF NOT EXISTS courses (
                    course_key TEXT PRIMARY KEY,
                    title TEXT NOT NULL DEFAULT '',
                    price INTEGER NOT NULL DEFAULT 390 CHECK(price >= 0),
                    access_url TEXT,
                    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT
                );
                """
            )

            migrations = [
                ("users", "referred_by", "INTEGER"),
                ("users", "username", "TEXT"),
                ("users", "created_at", "TEXT"),
                ("promocodes", "max_uses", "INTEGER"),
                ("promocodes", "uses", "INTEGER NOT NULL DEFAULT 0"),
                ("promocodes", "active", "INTEGER NOT NULL DEFAULT 1"),
                ("promocodes", "created_at", "TEXT"),
                ("purchases", "exam_code", "TEXT NOT NULL DEFAULT ''"),
                ("purchases", "product_type", "TEXT NOT NULL DEFAULT 'course'"),
                ("purchases", "subject_title", "TEXT NOT NULL DEFAULT ''"),
                ("purchases", "callback_id", "TEXT"),
                ("purchases", "access_url", "TEXT"),
                ("purchases", "status", "TEXT NOT NULL DEFAULT 'paid'"),
                ("purchases", "delivered_at", "TEXT"),
                ("courses", "title", "TEXT NOT NULL DEFAULT ''"),
            ]
            for table, column, definition in migrations:
                self.ensure_column(connection, table, column, definition)

            try:
                connection.execute(
                    """
                    CREATE UNIQUE INDEX IF NOT EXISTS idx_purchases_callback_id
                    ON purchases(callback_id)
                    """
                )
            except sqlite3.IntegrityError:
                logger.warning("В старой базе обнаружены повторные callback_id.")

            connection.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_purchases_user_course
                ON purchases(user_id, product_type, category_code, exam_code, school_code, subject_code)
                """
            )
            connection.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_purchases_status
                ON purchases(status)
                """
            )
            connection.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_users_username
                ON users(lower(username))
                """
            )

            seeded = connection.execute(
                "SELECT value FROM settings WHERE key = 'courses_seeded'"
            ).fetchone()

            if not seeded:
                seed_rows = []
                for cat in PAID_CATEGORIES:
                    for exam in EXAMS:
                        for school in SCHOOLS:
                            for subject_code, subject_name in DEFAULT_SUBJECTS.items():
                                key = course_link_key(cat, exam, school, subject_code)
                                initial_url = normalize_telegram_link(
                                    COURSE_LINKS.get(key)
                                )
                                seed_rows.append(
                                    (key, subject_name, DEFAULT_COURSE_PRICE, initial_url)
                                )

                connection.executemany(
                    """
                    INSERT OR IGNORE INTO courses (course_key, title, price, access_url)
                    VALUES (?, ?, ?, ?)
                    """,
                    seed_rows,
                )
                connection.execute(
                    """
                    INSERT OR REPLACE INTO settings (key, value)
                    VALUES ('courses_seeded', '1')
                    """
                )

            empty_titles = connection.execute(
                "SELECT course_key FROM courses WHERE title = '' OR title IS NULL"
            ).fetchall()
            for row in empty_titles:
                parts = str(row["course_key"]).split(":")
                if len(parts) == 4:
                    title = DEFAULT_SUBJECTS.get(parts[3], parts[3])
                    connection.execute(
                        "UPDATE courses SET title = ? WHERE course_key = ?",
                        (title, row["course_key"]),
                    )

            initial_cheats_url = normalize_telegram_link(CHEATSHEETS_CHANNEL_URL)
            connection.execute(
                """
                INSERT OR IGNORE INTO settings (key, value)
                VALUES ('cheatsheets_url', ?)
                """,
                (initial_cheats_url,),
            )

            connection.execute(
                """
                INSERT OR IGNORE INTO promocodes (code, amount, max_uses, uses, active)
                VALUES ('START100', 100, NULL, 0, 1)
                """
            )
            connection.execute(
                """
                UPDATE users
                SET created_at = CURRENT_TIMESTAMP
                WHERE created_at IS NULL
                """
            )
            connection.commit()

    # -------------------- Каталог и настройки --------------------

    def get_course(self, course_key: str) -> Optional[dict]:
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT course_key, title, price, access_url
                FROM courses
                WHERE course_key = ?
                """,
                (course_key,),
            ).fetchone()
            if not row:
                return None
            parts = str(row["course_key"]).split(":")
            subject_code = parts[3] if len(parts) == 4 else ""
            title = row["title"] or DEFAULT_SUBJECTS.get(subject_code, subject_code)
            return {
                "course_key": str(row["course_key"]),
                "subject_code": subject_code,
                "title": str(title),
                "price": int(row["price"]),
                "access_url": normalize_telegram_link(row["access_url"]),
            }

    def get_courses_for_school(
        self, category_code: str, exam_code: str, school_code: str
    ) -> list[dict]:
        prefix = f"{category_code}:{exam_code}:{school_code}:"
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT rowid, course_key, title, price, access_url
                FROM courses
                WHERE substr(course_key, 1, ?) = ?
                """,
                (len(prefix), prefix),
            ).fetchall()

        courses = []
        for row in rows:
            subject_code = str(row["course_key"]).rsplit(":", 1)[-1]
            title = row["title"] or DEFAULT_SUBJECTS.get(subject_code, subject_code)
            courses.append(
                {
                    "rowid": int(row["rowid"]),
                    "course_key": str(row["course_key"]),
                    "subject_code": subject_code,
                    "title": str(title),
                    "price": int(row["price"]),
                    "access_url": normalize_telegram_link(row["access_url"]),
                }
            )

        courses.sort(
            key=lambda item: (
                SUBJECT_ORDER.get(item["subject_code"], 999),
                item["rowid"],
            )
        )
        return courses

    def add_course(
        self,
        category_code: str,
        exam_code: str,
        school_code: str,
        title: str,
        price: int,
        access_url: Optional[str],
    ) -> str:
        with self.connect() as connection:
            for _ in range(10):
                subject_code = f"c{secrets.token_hex(3)}"
                key = course_link_key(category_code, exam_code, school_code, subject_code)
                try:
                    connection.execute(
                        """
                        INSERT INTO courses (course_key, title, price, access_url, updated_at)
                        VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
                        """,
                        (key, title, price, access_url),
                    )
                    connection.commit()
                    return key
                except sqlite3.IntegrityError:
                    continue
        raise RuntimeError("Не удалось сгенерировать уникальный код курса.")

    def delete_course(self, course_key: str) -> bool:
        with self.connect() as connection:
            cursor = connection.execute(
                "DELETE FROM courses WHERE course_key = ?",
                (course_key,),
            )
            connection.commit()
            return cursor.rowcount > 0

    def set_course_title(self, course_key: str, title: str) -> bool:
        with self.connect() as connection:
            cursor = connection.execute(
                """
                UPDATE courses
                SET title = ?, updated_at = CURRENT_TIMESTAMP
                WHERE course_key = ?
                """,
                (title, course_key),
            )
            connection.commit()
            return cursor.rowcount > 0

    def set_course_price(self, course_key: str, price: int) -> bool:
        with self.connect() as connection:
            cursor = connection.execute(
                """
                UPDATE courses
                SET price = ?, updated_at = CURRENT_TIMESTAMP
                WHERE course_key = ?
                """,
                (price, course_key),
            )
            connection.commit()
            return cursor.rowcount > 0

    def set_all_courses_price(self, price: int) -> int:
        with self.connect() as connection:
            cursor = connection.execute(
                """
                UPDATE courses
                SET price = ?, updated_at = CURRENT_TIMESTAMP
                """,
                (price,),
            )
            connection.commit()
            return cursor.rowcount

    def set_course_url(self, course_key: str, url: Optional[str]) -> bool:
        with self.connect() as connection:
            cursor = connection.execute(
                """
                UPDATE courses
                SET access_url = ?, updated_at = CURRENT_TIMESTAMP
                WHERE course_key = ?
                """,
                (url, course_key),
            )
            connection.commit()
            return cursor.rowcount > 0

    def deliver_pending_for_course(
        self, course_key: str, access_url: str
    ) -> list[tuple[int, int, str]]:
        """Выдаёт ссылку всем пользователям, у которых этот курс ожидает выдачи."""
        parsed = parse_course_key(course_key)
        if not parsed:
            return []
        category_code, exam_code, school_code, subject_code = parsed

        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute(
                """
                SELECT id, user_id, subject_title
                FROM purchases
                WHERE product_type = 'course'
                AND category_code = ?
                AND exam_code = ?
                AND school_code = ?
                AND subject_code = ?
                AND status IN ('paid', 'pending')
                ORDER BY id ASC
                """,
                (category_code, exam_code, school_code, subject_code),
            ).fetchall()

            if not rows:
                connection.commit()
                return []

            connection.execute(
                """
                UPDATE purchases
                SET access_url = ?,
                    status = 'delivered',
                    delivered_at = COALESCE(delivered_at, CURRENT_TIMESTAMP)
                WHERE product_type = 'course'
                  AND category_code = ?
                  AND exam_code = ?
                  AND school_code = ?
                  AND subject_code = ?
                  AND status IN ('paid', 'pending')
                """,
                (access_url, category_code, exam_code, school_code, subject_code),
            )
            connection.commit()
            return [
                (
                    int(r["id"]),
                    int(r["user_id"]),
                    str(r["subject_title"] or DEFAULT_SUBJECTS.get(subject_code, subject_code)),
                )
                for r in rows
            ]

    def deliver_pending_cheatsheets(self, access_url: str) -> list[tuple[int, int]]:
        """Выдаёт ссылку пользователям с ожидающими заказами на шпаргалки."""
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute(
                """
                SELECT id, user_id
                FROM purchases
                WHERE product_type = 'cheatsheet'
                  AND status IN ('paid', 'pending')
                ORDER BY id ASC
                """
            ).fetchall()

            if not rows:
                connection.commit()
                return []

            connection.execute(
                """
                UPDATE purchases
                SET access_url = ?,
                    status = 'delivered',
                    delivered_at = COALESCE(delivered_at, CURRENT_TIMESTAMP)
                WHERE product_type = 'cheatsheet'
                  AND status IN ('paid', 'pending')
                """,
                (access_url,),
            )
            connection.commit()
            return [(int(r["id"]), int(r["user_id"])) for r in rows]

    def get_setting(self, key: str) -> Optional[str]:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT value FROM settings WHERE key = ?",
                (key,),
            ).fetchone()
            return row["value"] if row else None

    def set_setting(self, key: str, value: Optional[str]) -> None:
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO settings (key, value)
                VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, value),
            )
            connection.commit()

    # -------------------- Пользователи и заказы --------------------

    @staticmethod
    def _normalize_username(username: Optional[str]) -> Optional[str]:
        return username.lstrip("@").lower() if username else None

    def register_user(
        self,
        user_id: int,
        referrer_id: Optional[int] = None,
        username: Optional[str] = None,
    ) -> tuple[bool, bool]:
        normalized = self._normalize_username(username)
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")

            existing = connection.execute(
                "SELECT 1 FROM users WHERE user_id = ?",
                (user_id,),
            ).fetchone()

            if existing:
                if normalized is not None:
                    connection.execute(
                        "UPDATE users SET username = ? WHERE user_id = ?",
                        (normalized, user_id),
                    )
                connection.commit()
                return False, False

            valid_referrer = None
            if referrer_id and referrer_id != user_id:
                referrer = connection.execute(
                    "SELECT 1 FROM users WHERE user_id = ?",
                    (referrer_id,),
                ).fetchone()
                if referrer:
                    valid_referrer = referrer_id

            connection.execute(
                """
                INSERT INTO users (user_id, username, referred_by)
                VALUES (?, ?, ?)
                """,
                (user_id, normalized, valid_referrer),
            )

            if valid_referrer:
                connection.execute(
                    """
                    UPDATE users
                    SET balance = balance + ?, referrals = referrals + 1
                    WHERE user_id = ?
                    """,
                    (REFERRAL_BONUS, valid_referrer),
                )

            connection.commit()
            return True, valid_referrer is not None

    def get_profile(
        self, user_id: int, username: Optional[str] = None
    ) -> tuple[int, int]:
        normalized = self._normalize_username(username)
        with self.connect() as connection:
            connection.execute(
                "INSERT OR IGNORE INTO users (user_id, username) VALUES (?, ?)",
                (user_id, normalized),
            )
            if normalized is not None:
                connection.execute(
                    "UPDATE users SET username = ? WHERE user_id = ? AND (username IS NULL OR username != ?)",
                    (normalized, user_id, normalized),
                )
            row = connection.execute(
                "SELECT balance, referrals FROM users WHERE user_id = ?",
                (user_id,),
            ).fetchone()
            connection.commit()
            return (int(row["balance"]), int(row["referrals"])) if row else (0, 0)

    def get_owned_course_keys(self, user_id: int) -> set[str]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT DISTINCT category_code, exam_code, school_code, subject_code
                FROM purchases
                WHERE user_id = ? AND product_type = 'course'
                """,
                (user_id,),
            ).fetchall()
        return {
            course_link_key(
                str(r["category_code"]),
                str(r["exam_code"]),
                str(r["school_code"]),
                str(r["subject_code"]),
            )
            for r in rows
        }

    def get_user_courses(self, user_id: int) -> list[dict]:
        """Возвращает уникальные купленные платные курсы пользователя с актуальными ссылками."""
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT p.id, p.category_code, p.exam_code, p.school_code,
                       p.subject_code, p.subject_title, p.access_url, p.status,
                       c.access_url AS catalog_url, c.title AS catalog_title
                FROM purchases p
                LEFT JOIN courses c
                  ON c.course_key = (
                      p.category_code || ':' || p.exam_code || ':' || p.school_code || ':' || p.subject_code
                  )
                WHERE p.user_id = ? AND p.product_type = 'course'
                ORDER BY p.id DESC
                """,
                (user_id,),
            ).fetchall()

        seen: set[str] = set()
        result: list[dict] = []
        for r in rows:
            key = course_link_key(
                str(r["category_code"]),
                str(r["exam_code"]),
                str(r["school_code"]),
                str(r["subject_code"]),
            )
            if key in seen:
                continue
            seen.add(key)
            url = normalize_telegram_link(r["catalog_url"]) or normalize_telegram_link(
                r["access_url"]
            )
            title = (
                r["catalog_title"]
                or r["subject_title"]
                or DEFAULT_SUBJECTS.get(str(r["subject_code"]), str(r["subject_code"]))
            )
            result.append(
                {
                    "order_id": int(r["id"]),
                    "course_key": key,
                    "category_code": str(r["category_code"]),
                    "exam_code": str(r["exam_code"]),
                    "school_code": str(r["school_code"]),
                    "title": str(title),
                    "access_url": url,
                    "status": "delivered" if url else str(r["status"]),
                }
            )
        return result

    def get_course_purchase(
        self,
        user_id: int,
        category_code: str,
        exam_code: str,
        school_code: str,
        subject_code: str,
    ) -> Optional[dict]:
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT id, access_url, status
                FROM purchases
                WHERE user_id = ?
                  AND product_type = 'course'
                  AND category_code = ?
                  AND exam_code = ?
                  AND school_code = ?
                  AND subject_code = ?
                ORDER BY id DESC
                LIMIT 1
                """,
                (user_id, category_code, exam_code, school_code, subject_code),
            ).fetchone()
            if not row:
                return None
            return {
                "id": int(row["id"]),
                "access_url": normalize_telegram_link(row["access_url"]),
                "status": str(row["status"]),
            }

    def add_balance(self, user_id: int, amount: int) -> int:
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "INSERT OR IGNORE INTO users (user_id) VALUES (?)",
                (user_id,),
            )
            connection.execute(
                "UPDATE users SET balance = balance + ? WHERE user_id = ?",
                (amount, user_id),
            )
            row = connection.execute(
                "SELECT balance FROM users WHERE user_id = ?",
                (user_id,),
            ).fetchone()
            connection.commit()
            return int(row["balance"])

    def find_user(self, identifier: str) -> Optional[sqlite3.Row]:
        value = identifier.strip()
        if not value:
            return None

        with self.connect() as connection:
            username = value.lstrip("@").lower()
            by_username = connection.execute(
                """
                SELECT user_id, username, balance
                FROM users
                WHERE lower(username) = ?
                LIMIT 1
                """,
                (username,),
            ).fetchone()
            if by_username:
                return by_username

            if not value.isdigit():
                return None

            return connection.execute(
                """
                SELECT user_id, username, balance
                FROM users
                WHERE user_id = ?
                LIMIT 1
                """,
                (int(value),),
            ).fetchone()

    def update_username(self, user_id: int, username: Optional[str]) -> bool:
        normalized = self._normalize_username(username)
        with self.connect() as connection:
            cursor = connection.execute(
                "UPDATE users SET username = ? WHERE user_id = ?",
                (normalized, user_id),
            )
            connection.commit()
            return cursor.rowcount > 0

    def subtract_balance(self, user_id: int, amount: int) -> tuple[str, int]:
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT balance FROM users WHERE user_id = ?",
                (user_id,),
            ).fetchone()

            if not row:
                connection.commit()
                return "not_found", 0

            balance = int(row["balance"])
            if balance < amount:
                connection.commit()
                return "insufficient", balance

            connection.execute(
                "UPDATE users SET balance = balance - ? WHERE user_id = ?",
                (amount, user_id),
            )
            connection.commit()
            return "success", balance - amount

    def create_order(
        self,
        user_id: int,
        category_code: str,
        exam_code: str,
        product_type: str,
        school_code: str,
        subject_code: str,
        subject_title: str,
        price: int,
        callback_id: str,
        access_url: Optional[str],
        username: Optional[str] = None,
    ) -> tuple[str, int, int, str, Optional[str]]:
        normalized_username = self._normalize_username(username)
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")

            previous = connection.execute(
                "SELECT id, status, access_url FROM purchases WHERE callback_id = ?",
                (callback_id,),
            ).fetchone()

            if previous:
                balance_row = connection.execute(
                    "SELECT balance FROM users WHERE user_id = ?",
                    (user_id,),
                ).fetchone()
                connection.commit()
                return (
                    "already_processed",
                    int(balance_row["balance"]) if balance_row else 0,
                    int(previous["id"]),
                    str(previous["status"]),
                    normalize_telegram_link(previous["access_url"]) or access_url,
                )

            connection.execute(
                "INSERT OR IGNORE INTO users (user_id, username) VALUES (?, ?)",
                (user_id, normalized_username),
            )
            if normalized_username is not None:
                connection.execute(
                    "UPDATE users SET username = ? WHERE user_id = ? AND username IS NULL",
                    (normalized_username, user_id),
                )

            if product_type == "cheatsheet":
                existing = connection.execute(
                    """
                    SELECT id, status, access_url
                    FROM purchases
                    WHERE user_id = ? AND product_type = 'cheatsheet'
                    ORDER BY id DESC
                    LIMIT 1
                    """,
                    (user_id,),
                ).fetchone()

                if existing:
                    effective_url = access_url or normalize_telegram_link(
                        existing["access_url"]
                    )
                    if access_url and existing["access_url"] != access_url:
                        connection.execute(
                            """
                            UPDATE purchases
                            SET access_url = ?,
                                status = 'delivered',
                                delivered_at = COALESCE(delivered_at, CURRENT_TIMESTAMP)
                            WHERE id = ?
                            """,
                            (access_url, existing["id"]),
                        )

                    balance_row = connection.execute(
                        "SELECT balance FROM users WHERE user_id = ?",
                        (user_id,),
                    ).fetchone()
                    connection.commit()

                    status = "delivered" if effective_url else str(existing["status"])
                    return (
                        "existing_free",
                        int(balance_row["balance"]) if balance_row else 0,
                        int(existing["id"]),
                        status,
                        effective_url,
                    )

            if product_type == "course":
                owned = connection.execute(
                    """
                    SELECT id, status, access_url
                    FROM purchases
                    WHERE user_id = ?
                      AND product_type = 'course'
                      AND category_code = ?
                      AND exam_code = ?
                      AND school_code = ?
                      AND subject_code = ?
                    ORDER BY id DESC
                    LIMIT 1
                    """,
                    (user_id, category_code, exam_code, school_code, subject_code),
                ).fetchone()

                if owned:
                    effective_url = access_url or normalize_telegram_link(
                        owned["access_url"]
                    )
                    if access_url and owned["access_url"] != access_url:
                        connection.execute(
                            """
                            UPDATE purchases
                            SET access_url = ?,
                                status = 'delivered',
                                delivered_at = COALESCE(delivered_at, CURRENT_TIMESTAMP)
                            WHERE id = ?
                            """,
                            (access_url, owned["id"]),
                        )
                    balance_row = connection.execute(
                        "SELECT balance FROM users WHERE user_id = ?",
                        (user_id,),
                    ).fetchone()
                    connection.commit()
                    status = "delivered" if effective_url else str(owned["status"])
                    return (
                        "already_owned",
                        int(balance_row["balance"]) if balance_row else 0,
                        int(owned["id"]),
                        status,
                        effective_url,
                    )

            if price > 0:
                cursor = connection.execute(
                    """
                    UPDATE users
                    SET balance = balance - ?
                    WHERE user_id = ? AND balance >= ?
                    """,
                    (price, user_id, price),
                )
                if cursor.rowcount != 1:
                    balance_row = connection.execute(
                        "SELECT balance FROM users WHERE user_id = ?",
                        (user_id,),
                    ).fetchone()
                    connection.commit()
                    return (
                        "insufficient",
                        int(balance_row["balance"]) if balance_row else 0,
                        0,
                        "",
                        None,
                    )

            if access_url:
                order_status = "delivered"
            elif price == 0:
                order_status = "pending"
            else:
                order_status = "paid"

            cursor = connection.execute(
                """
                INSERT INTO purchases (
                    user_id, category_code, exam_code, product_type,
                    school_code, subject_code, subject_title, price,
                    callback_id, access_url, status, delivered_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                        CASE WHEN ? = 1 THEN CURRENT_TIMESTAMP ELSE NULL END)
                """,
                (
                    user_id,
                    category_code,
                    exam_code,
                    product_type,
                    school_code,
                    subject_code,
                    subject_title,
                    price,
                    callback_id,
                    access_url,
                    order_status,
                    1 if access_url else 0,
                ),
            )
            order_id = int(cursor.lastrowid)

            balance_row = connection.execute(
                "SELECT balance FROM users WHERE user_id = ?",
                (user_id,),
            ).fetchone()
            connection.commit()

            return (
                "success",
                int(balance_row["balance"]) if balance_row else 0,
                order_id,
                order_status,
                access_url,
            )

    def redeem_promo(self, user_id: int, code: str) -> tuple[str, int]:
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "INSERT OR IGNORE INTO users (user_id) VALUES (?)",
                (user_id,),
            )

            promo = connection.execute(
                "SELECT amount, max_uses, uses, active FROM promocodes WHERE code = ?",
                (code,),
            ).fetchone()

            if not promo:
                connection.commit()
                return "not_found", 0

            amount = int(promo["amount"])
            max_uses = promo["max_uses"]
            uses = int(promo["uses"])

            if not promo["active"] or (max_uses is not None and uses >= int(max_uses)):
                connection.commit()
                return "unavailable", 0

            used = connection.execute(
                "SELECT 1 FROM promo_redemptions WHERE user_id = ? AND code = ?",
                (user_id, code),
            ).fetchone()
            if used:
                connection.commit()
                return "already_used", 0

            connection.execute(
                "INSERT INTO promo_redemptions (user_id, code) VALUES (?, ?)",
                (user_id, code),
            )
            connection.execute(
                "UPDATE users SET balance = balance + ? WHERE user_id = ?",
                (amount, user_id),
            )

            new_uses = uses + 1
            active = 0 if (max_uses is not None and new_uses >= int(max_uses)) else 1
            connection.execute(
                "UPDATE promocodes SET uses = ?, active = ? WHERE code = ?",
                (new_uses, active, code),
            )
            connection.commit()
            return "ok", amount

    def get_history(self, user_id: int, limit: int = 10) -> list[sqlite3.Row]:
        limit = max(1, min(limit, 50))
        with self.connect() as connection:
            return connection.execute(
                """
                SELECT id, category_code, exam_code, product_type,
                       school_code, subject_code, subject_title, price,
                       access_url, status, purchased_at, delivered_at
                FROM purchases
                WHERE user_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (user_id, limit),
            ).fetchall()

    def get_pending_orders(self, limit: int = 15) -> list[sqlite3.Row]:
        with self.connect() as connection:
            return connection.execute(
                """
                SELECT id, user_id, category_code, exam_code,
                       product_type, school_code, subject_code,
                       subject_title, price, purchased_at
                FROM purchases
                WHERE status IN ('paid', 'pending')
                ORDER BY id ASC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()

    def mark_order_delivered(
        self, order_id: int
    ) -> tuple[Optional[sqlite3.Row], bool]:
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            order = connection.execute(
                """
                SELECT id, user_id, category_code, exam_code, product_type,
                       school_code, subject_code, access_url, status
                FROM purchases
                WHERE id = ?
                """,
                (order_id,),
            ).fetchone()

            if not order:
                connection.commit()
                return None, False

            if order["status"] not in ("paid", "pending"):
                connection.commit()
                return order, False

            resolved_url = normalize_telegram_link(order["access_url"])
            if not resolved_url:
                if order["product_type"] == "cheatsheet":
                    setting_row = connection.execute(
                        "SELECT value FROM settings WHERE key = 'cheatsheets_url'"
                    ).fetchone()
                    resolved_url = normalize_telegram_link(
                        setting_row["value"] if setting_row else None
                    )
                else:
                    key = course_link_key(
                        str(order["category_code"]),
                        str(order["exam_code"]),
                        str(order["school_code"]),
                        str(order["subject_code"]),
                    )
                    course_row = connection.execute(
                        "SELECT access_url FROM courses WHERE course_key = ?",
                        (key,),
                    ).fetchone()
                    resolved_url = normalize_telegram_link(
                        course_row["access_url"] if course_row else None
                    )

            cursor = connection.execute(
                """
                UPDATE purchases
                SET status = 'delivered',
                    access_url = COALESCE(?, access_url),
                    delivered_at = CURRENT_TIMESTAMP
                WHERE id = ? AND status IN ('paid', 'pending')
                """,
                (resolved_url, order_id),
            )
            updated_row = connection.execute(
                """
                SELECT id, user_id, product_type, subject_code, access_url, status
                FROM purchases
                WHERE id = ?
                """,
                (order_id,),
            ).fetchone()
            connection.commit()
            return updated_row, cursor.rowcount == 1

    def create_promo(
        self, code: str, amount: int, max_uses: Optional[int]
    ) -> bool:
        try:
            with self.connect() as connection:
                connection.execute(
                    """
                    INSERT INTO promocodes (code, amount, max_uses, uses, active)
                    VALUES (?, ?, ?, 0, 1)
                    """,
                    (code, amount, max_uses),
                )
                connection.commit()
                return True
        except sqlite3.IntegrityError:
            return False

    def get_stats(self) -> dict[str, int]:
        with self.connect() as connection:
            user_row = connection.execute(
                """
                SELECT
                    COUNT(*) AS users,
                    COALESCE(SUM(balance), 0) AS total_balance,
                    SUM(CASE WHEN created_at >= datetime('now', '-1 day') THEN 1 ELSE 0 END) AS new_users_24h
                FROM users
                """
            ).fetchone()

            order_row = connection.execute(
                """
                SELECT
                    COUNT(*) AS purchases,
                    SUM(CASE WHEN status IN ('paid', 'pending') THEN 1 ELSE 0 END) AS pending,
                    SUM(CASE WHEN status = 'delivered' THEN 1 ELSE 0 END) AS delivered,
                    COALESCE(SUM(CASE WHEN price > 0 THEN price ELSE 0 END), 0) AS revenue,
                    SUM(CASE WHEN price > 0 THEN 1 ELSE 0 END) AS paid_orders,
                    SUM(CASE WHEN product_type = 'cheatsheet' THEN 1 ELSE 0 END) AS free_orders
                FROM purchases
                """
            ).fetchone()

            course_row = connection.execute(
                """
                SELECT
                    COUNT(*) AS total_courses,
                    SUM(CASE WHEN access_url IS NOT NULL AND access_url != '' THEN 1 ELSE 0 END) AS linked_courses
                FROM courses
                """
            ).fetchone()

            active_promos = connection.execute(
                "SELECT COUNT(*) AS n FROM promocodes WHERE active = 1"
            ).fetchone()["n"]

            return {
                "users": int(user_row["users"] or 0),
                "new_users_24h": int(user_row["new_users_24h"] or 0),
                "total_balance": int(user_row["total_balance"] or 0),
                "purchases": int(order_row["purchases"] or 0),
                "pending": int(order_row["pending"] or 0),
                "delivered": int(order_row["delivered"] or 0),
                "revenue": int(order_row["revenue"] or 0),
                "paid_orders": int(order_row["paid_orders"] or 0),
                "free_orders": int(order_row["free_orders"] or 0),
                "active_promos": int(active_promos or 0),
                "total_courses": int(course_row["total_courses"] or 0),
                "linked_courses": int(course_row["linked_courses"] or 0),
            }

    def reset_stats(self) -> None:
        with self.connect() as connection:
            connection.execute("DELETE FROM purchases")
            connection.commit()

    def get_all_user_ids(self) -> list[int]:
        with self.connect() as connection:
            rows = connection.execute("SELECT user_id FROM users").fetchall()
            return [int(row["user_id"]) for row in rows]


db = Database(DB_NAME)
