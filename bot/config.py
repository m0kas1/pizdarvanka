import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def load_dotenv_file(env_path: Path) -> None:
    """Подгружает переменные из локального .env файла (если он есть)."""
    if not env_path.is_file():
        return
    try:
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip("'\"")
            if key and key not in os.environ:
                os.environ[key] = value
    except OSError:
        pass


load_dotenv_file(BASE_DIR / ".env")

TOKEN = os.getenv("BOT_TOKEN", "").strip()
if not TOKEN:
    raise RuntimeError(
        "Не задан BOT_TOKEN. Добавь токен бота в переменные окружения или в файл .env."
    )

raw_admin_id = os.getenv("ADMIN_ID", "").strip()
if not raw_admin_id.isdigit():
    raise RuntimeError(
        "Не задан корректный ADMIN_ID (числовой Telegram ID) в переменных окружения или .env."
    )
ADMIN_ID = int(raw_admin_id)

SUPPORT_LINK = os.getenv("SUPPORT_LINK", "https://t.me/elsajeahn").strip()
REVIEWS_LINK = os.getenv("REVIEWS_LINK", "https://t.me/+7w4q6YtXCuIxYmUy").strip()

DB_NAME = os.getenv("DB_PATH", str(BASE_DIR / "shop_database.db")).strip()

DEFAULT_COURSE_PRICE = int(os.getenv("DEFAULT_COURSE_PRICE", "390"))
REFERRAL_BONUS = int(os.getenv("REFERRAL_BONUS", "50"))
MAX_TOP_UP = 10_000_000

# Обязательная подписка (бот должен быть администратором канала).
SUBSCRIPTION_CHANNEL_ID = os.getenv("SUBSCRIPTION_CHANNEL_ID", "@slivhub_course").strip()
SUBSCRIPTION_CHANNEL_URL = os.getenv(
    "SUBSCRIPTION_CHANNEL_URL", "https://t.me/slivhub_course"
).strip()
SUBSCRIPTION_CACHE_TTL = float(os.getenv("SUBSCRIPTION_CACHE_TTL", "45.0"))

# Пауза (в секундах) между удалением старого баннера и отправкой нового.
BANNER_TRANSITION_DELAY = float(os.getenv("BANNER_TRANSITION_DELAY", "0.25"))

# Баннеры (если файла нет, бот автоматически отправит текст).
ASSETS_DIR = Path(os.getenv("ASSETS_DIR", str(BASE_DIR)))
WELCOME_IMAGE_PATH = ASSETS_DIR / "welcome_banner.png"
BANNER_FORMAT_PATH = ASSETS_DIR / "banner_format.png"
BANNER_EXAM_PATH = ASSETS_DIR / "banner_exam.jpg"
BANNER_SCHOOL_PATH = ASSETS_DIR / "banner_school.png"
BANNER_SUBJECT_PATH = ASSETS_DIR / "banner_subject.jpg"
BANNER_CHEATS_PATH = ASSETS_DIR / "banner_cheats.jpg"

# Стартовые значения для самого первого заполнения БД.
CHEATSHEETS_CHANNEL_URL = ""
COURSE_LINKS: dict[str, str] = {}

# ============================================================
# КАТАЛОГ
# ============================================================

CATEGORIES = {
    "semi": "Полугодовой курс",
    "intens": "Интенсивные курсы",
    "cheats": "Шпаргалки [Бесплатно]",
}

PAID_CATEGORIES = ("semi", "intens")

EXAMS = {
    "ege": "ЕГЭ",
    "oge": "ОГЭ",
}

SCHOOLS = {
    "um": "Умскул",
    "100b": "100Б Репетитор",
    "egel": "ЕГЭLAND",
}

DEFAULT_SUBJECTS = {
    "rus": "Русский язык",
    "math": "Профильная математика",
    "soc": "Обществознание",
    "hist": "История",
    "inf": "Информатика",
    "bio": "Биология",
}

SUBJECT_ORDER = {code: idx for idx, code in enumerate(DEFAULT_SUBJECTS)}
