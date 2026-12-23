from __future__ import annotations

import re
import unicodedata
from typing import Protocol

from services.classification.constants import MECHANICS_KEYWORDS, UNCATEGORIZED
from services.classification.detector import detect_language_and_script


class ClassifiableResource(Protocol):
    title: str | None
    text: str
    description: str | None
    extracted_text: str | None
    media_metadata: dict
    language_code: str
    subject_category: str
    is_classified: bool


def _normalize(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text).casefold()
    return re.sub(r"[\W_]+", " ", normalized, flags=re.UNICODE).strip()


def classify_mechanics_subject(file_name: str | None, text: str | None) -> str:
    """Return the uniquely best keyword category, or Uncategorized on ambiguity."""
    source = _normalize(" ".join(part for part in (file_name, text) if part))
    if not source:
        return UNCATEGORIZED

    scores = {
        category: sum(
            1
            for keyword in keywords
            if _normalize(keyword) and _normalize(keyword) in source
        )
        for category, keywords in MECHANICS_KEYWORDS.items()
    }
    highest = max(scores.values(), default=0)
    if highest == 0:
        return UNCATEGORIZED
    winners = [category for category, score in scores.items() if score == highest]
    return winners[0] if len(winners) == 1 else UNCATEGORIZED


def classify_resource(file_name: str | None, text: str | None) -> tuple[str, str]:
    return (
        detect_language_and_script(file_name, text),
        classify_mechanics_subject(file_name, text),
    )


def classify_raw_content(
    resource: ClassifiableResource,
    extracted_text: str | None = None,
) -> None:
    metadata = resource.media_metadata or {}
    file_name = metadata.get("file_name")
    if not isinstance(file_name, str) or not file_name.strip():
        file_name = resource.title
    text = "\n".join(
        part
        for part in (resource.title or "", resource.description or "", resource.text or "")
        if part
    )
    extracted_text = extracted_text or getattr(resource, "extracted_text", None)
    if extracted_text:
        text = f"{text}\n{extracted_text}"
    resource.language_code, resource.subject_category = classify_resource(
        file_name,
        text,
    )
    resource.is_classified = True
