import json
from pathlib import Path
from functools import lru_cache

LOCALES_DIR = Path(__file__).resolve().parent.parent / "locales"


@lru_cache(maxsize=None)
def _load_locale(language_code: str) -> dict:
    path = LOCALES_DIR / f"{language_code}.json"
    if not path.exists():
        # Xavfsizlik uchun standart tilga qaytish
        path = LOCALES_DIR / "uz_latn.json"
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def translate(language_code: str, key: str, **kwargs) -> str:
    """
    Foydalanish: translate("ru", "books_in_category", category="Matematika", language="Русский")
    kwargs -> matn ichidagi {placeholder}larni to'ldiradi.
    """
    data = _load_locale(language_code)
    text = data.get(key, key)  # kalit topilmasa, kalitning o'zini qaytaramiz (debug uchun qulay)
    try:
        return text.format(**kwargs) if kwargs else text
    except KeyError:
        return text
