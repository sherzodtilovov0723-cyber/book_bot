from __future__ import annotations

import re
from typing import Any


URL_PATTERN = re.compile(r"https?://[^\s<>()]+", re.IGNORECASE)
_TRAILING_PUNCTUATION = ".,;:!?"
_CONTEXT_EDGE_CHARACTERS = " \t.,;:!?-—|"
_MAX_CONTEXT_LENGTH = 240


def _utf16_slice(text: str, offset: int, length: int) -> tuple[int, int]:
    encoded = text.encode("utf-16-le")
    start = min(offset * 2, len(encoded))
    end = min((offset + length) * 2, len(encoded))
    return (
        len(encoded[:start].decode("utf-16-le", errors="ignore")),
        len(encoded[:end].decode("utf-16-le", errors="ignore")),
    )


def _context_around(text: str, start: int, end: int) -> str:
    line_start = text.rfind("\n", 0, start) + 1
    line_end = text.find("\n", end)
    if line_end == -1:
        line_end = len(text)
    before = text[line_start:start].rstrip(_CONTEXT_EDGE_CHARACTERS)
    after = text[end:line_end].lstrip(_CONTEXT_EDGE_CHARACTERS)
    if len(before) + len(after) > _MAX_CONTEXT_LENGTH:
        before_limit = _MAX_CONTEXT_LENGTH // 2
        after_limit = _MAX_CONTEXT_LENGTH - before_limit
        before = before[-before_limit:]
        after = after[:after_limit]
    return " ".join(part for part in (before, after) if part)


def extract_link_contexts(
    text: str,
    entities: tuple[Any, ...] | list[Any] | None = None,
) -> list[dict[str, str]]:
    """Return unique HTTP(S) URLs and nearby visible text."""
    found: dict[str, str] = {}

    for match in URL_PATTERN.finditer(text):
        url = match.group().rstrip(_TRAILING_PUNCTUATION)
        if url:
            end = match.start() + len(url)
            found.setdefault(url, _context_around(text, match.start(), end))

    for entity in entities or ():
        url = getattr(entity, "url", None)
        if not isinstance(url, str) or not url.lower().startswith(("http://", "https://")):
            continue
        offset = getattr(entity, "offset", None)
        length = getattr(entity, "length", None)
        if isinstance(offset, int) and isinstance(length, int):
            start, end = _utf16_slice(text, offset, length)
            surrounding = _context_around(text, start, end)
            visible_text = text[start:end].strip()
            context = " ".join(
                part for part in (surrounding, visible_text) if part
            )
        else:
            context = ""
        found.setdefault(url, context)

    return [{"url": url, "context": context} for url, context in found.items()]
