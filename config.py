import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


def _read_env(name: str, default: str = "", *, strip: bool = True) -> str:
    value = os.getenv(name, default)
    if value is None:
        return default
    value = str(value)
    return value.strip() if strip else value


def _read_int_env(name: str, default: int = 0) -> int:
    value = _read_env(name, "")
    if not value:
        return default
    try:
        return int(value)
    except ValueError:
        return default


def parse_admin_ids(raw: str) -> list[int]:
    if not raw:
        return []
    ids: list[int] = []
    for chunk in raw.split(","):
        value = chunk.strip()
        if not value:
            continue
        try:
            ids.append(int(value))
        except ValueError:
            continue
    return ids


@dataclass
class Config:
    BOT_TOKEN: str = _read_env("BOT_TOKEN")
    BOT_USERNAME: str = _read_env("BOT_USERNAME")
    # Kitoblar saqlanadigan Telegram kanal (fayllarni forward/copy qilish uchun)
    CHANNEL_ID: int = _read_int_env("CHANNEL_ID")
    ADMIN_GROUP_ID: int | None = _read_int_env("ADMIN_GROUP_ID") or None
    # Production'da PostgreSQL: postgresql+asyncpg://user:pass@host:5432/dbname
    DATABASE_URL: str = _read_env("DATABASE_URL", "sqlite+aiosqlite:///books.db")
    ADMIN_IDS: list[int] = field(
        default_factory=lambda: parse_admin_ids(_read_env("ADMIN_IDS"))
    )
    LOCAL_ADMIN_PASSWORD: str = _read_env("LOCAL_ADMIN_PASSWORD")
    LOCAL_ADMIN_HOST: str = _read_env("LOCAL_ADMIN_HOST", "127.0.0.1")
    LOCAL_ADMIN_PORT: int = _read_int_env("LOCAL_ADMIN_PORT", 8765)
    LOCAL_ADMIN_PUBLIC_URL: str = _read_env(
        "LOCAL_ADMIN_PUBLIC_URL",
        "http://127.0.0.1:8765/",
    )
    OPENAI_API_KEY: str = _read_env("OPENAI_API_KEY")
    OPENAI_MODEL: str = _read_env("OPENAI_MODEL", "gpt-4o-mini")
    # Qo'llab-quvvatlanadigan tillar (kod -> ko'rinadigan nom /start menyusida)
    SUPPORTED_LANGUAGES = {
        "uz_latn": "🇺🇿 O'zbekcha",
        "ru": "🇷🇺 Русский",
        "en": "🇬🇧 English",
    }
    DEFAULT_LANGUAGE: str = "uz_latn"


config = Config()
