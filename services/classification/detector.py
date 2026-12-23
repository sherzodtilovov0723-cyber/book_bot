from __future__ import annotations

import re
import unicodedata

from services.classification.constants import (
    EN_LANGUAGE_KEYWORDS,
    RU_LANGUAGE_KEYWORDS,
    UZ_LATN_LANGUAGE_KEYWORDS,
)

UZBEK_CYRILLIC_LETTERS = frozenset("ўқғҳ")
RU_DISTINCTIVE_LETTERS = frozenset("ыщёэъ")


def _normalize(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text).casefold()
    return re.sub(r"[\W_]+", " ", normalized, flags=re.UNICODE).strip()


def _keyword_score(text: str, keywords: tuple[str, ...]) -> int:
    return sum(
        1
        for keyword in keywords
        if _normalize(keyword) and _normalize(keyword) in text
    )


def detect_language_and_script(
    file_name: str | None,
    text: str | None,
) -> str:
    """Detect a supported language, mapping Uzbek Cyrillic text to Uzbek."""
    combined = " ".join(part for part in (text, text, file_name) if part)
    if not combined.strip():
        return "unknown"

    cyrillic = [
        character.casefold()
        for character in combined
        if "\u0400" <= character <= "\u04ff"
    ]
    if cyrillic:
        if any(character in UZBEK_CYRILLIC_LETTERS for character in cyrillic):
            return "uz_latn"
        if any(character in RU_DISTINCTIVE_LETTERS for character in cyrillic):
            return "ru"
        normalized = _normalize(combined)
        if _keyword_score(normalized, RU_LANGUAGE_KEYWORDS) >= 2:
            return "ru"
        return "unknown"

    normalized = _normalize(combined)
    uzbek_score = _keyword_score(normalized, UZ_LATN_LANGUAGE_KEYWORDS)
    english_score = _keyword_score(normalized, EN_LANGUAGE_KEYWORDS)
    if uzbek_score > english_score and uzbek_score:
        return "uz_latn"
    if english_score > uzbek_score and english_score:
        return "en"
    return "unknown"
