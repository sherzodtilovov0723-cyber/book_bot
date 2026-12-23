from __future__ import annotations

import asyncio
import json
import logging
import re
import unicodedata
from collections import defaultdict
from pathlib import Path
from typing import Any, Mapping

from config import BASE_DIR
from services.classification.classifier import classify_mechanics_subject
from services.classification.detector import detect_language_and_script
from services.mechanics_catalog import SECTIONS

logger = logging.getLogger(__name__)
DEFAULT_LIBRARY_PATH = BASE_DIR / "JSONLAR" / "library.json"
LANGUAGE_ALIASES = {
    "uz": "uz",
    "uz_latn": "uz",
    "uz_lotin": "uz",
    "ru": "ru",
    "en": "eng",
    "eng": "eng",
}
DOMAIN_SECTION_HINTS = {
    "nazariy_mexanika": "Theoretical Mechanics",
    "osmon_mexanikasi": "Theoretical Mechanics",
    "matematik_usullar": "Theoretical Mechanics",
    "suyuqlik_gaz": "Fluid & Gas Mechanics",
    "elastiklik": "Solid Mechanics & Elasticity",
    "tmm_tutash_muhit": "Solid Mechanics & Elasticity",
    "materiallar_qarshiligi": "Strength of Materials",
    "qurilish_mexanikasi": "Applied & Engineering Mechanics",
}
VALID_SUBJECTS = {section.title for section in SECTIONS}


def _normalize(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return re.sub(r"[\W_]+", " ", normalized, flags=re.UNICODE).strip()


def _text_values(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return list(dict.fromkeys(
        item.strip() for item in value if isinstance(item, str) and item.strip()
    ))


def _record_language(record: Mapping[str, Any]) -> str:
    language = record.get("language")
    if isinstance(language, str):
        normalized = LANGUAGE_ALIASES.get(language.casefold())
        if normalized:
            return normalized
    return "unknown"


def _subject_for_domains(domains: list[str]) -> str | None:
    subjects = {
        DOMAIN_SECTION_HINTS[domain]
        for domain in domains
        if domain in DOMAIN_SECTION_HINTS
    }
    return next(iter(subjects)) if len(subjects) == 1 else None


def _keywords(record: Mapping[str, Any]) -> list[str]:
    value = record.get("keywords")
    if not isinstance(value, Mapping):
        return []
    return list(dict.fromkeys(
        keyword.strip()
        for language, terms in value.items()
        if language in {"uz", "ru", "en", "eng"}
        for keyword in _text_values(terms)
    ))


def _normalize_library_record(value: Any, position: int) -> dict[str, Any] | None:
    if not isinstance(value, Mapping):
        logger.warning("Skipping malformed library entry at index %s: not an object", position)
        return None
    msg_id = value.get("msg_id")
    if isinstance(msg_id, bool) or not isinstance(msg_id, int) or msg_id <= 0:
        logger.warning("Skipping malformed library entry at index %s: invalid msg_id", position)
        return None
    title = value.get("title")
    title = title.strip() if isinstance(title, str) else ""
    if not title:
        logger.warning("Skipping library entry with empty title: msg_id=%s", msg_id)
        return None
    raw_domain = value.get("domain")
    if isinstance(raw_domain, str):
        domains = [raw_domain.strip()] if raw_domain.strip() else []
    else:
        domains = _text_values(raw_domain)
    level = value.get("level")
    authors = _text_values(value.get("authors"))
    topics = _text_values(value.get("topics"))
    return {
        "msg_id": msg_id,
        "title": title,
        "link": value.get("link") if isinstance(value.get("link"), str) else "",
        "year": value.get("year") if isinstance(value.get("year"), int) else None,
        "pages": value.get("pages") if isinstance(value.get("pages"), int) else None,
        "language": _record_language(value),
        "domain": domains,
        "topics": topics,
        "level": level.strip() if isinstance(level, str) and level.strip() else None,
        "authors": authors,
        "keywords": _keywords(value),
        "description": (
            value.get("description_uz", "").strip()
            if isinstance(value.get("description_uz"), str)
            else ""
        ),
    }


class LibraryGroupingService:
    """Read-only historical library index plus an in-memory live-upload index."""

    def __init__(self, library_path: Path = DEFAULT_LIBRARY_PATH) -> None:
        self.library_path = library_path
        self._lock = asyncio.Lock()
        self._records: list[dict[str, Any]] = []
        self._by_message_id: dict[int, dict[str, Any]] = {}
        self._by_title: dict[str, dict[str, Any]] = {}
        self._groups: dict[str, dict[str, list[int]]] = {
            name: defaultdict(list)
            for name in ("domain", "topic", "language", "level", "author")
        }
        self._initialized = False

    @property
    def initialized(self) -> bool:
        return self._initialized

    async def initialize(self) -> int:
        """Load the JSON dataset off-loop and build its searchable group index."""
        if self._initialized:
            return len(self._records)
        async with self._lock:
            if self._initialized:
                return len(self._records)
            records = await asyncio.to_thread(self._read_library)
            self._records = records
            self._by_message_id = {record["msg_id"]: record for record in records}
            self._by_title = {
                _normalize(record["title"]): record
                for record in records
                if _normalize(record["title"])
            }
            self._groups = {
                name: defaultdict(list)
                for name in ("domain", "topic", "language", "level", "author")
            }
            for record in records:
                self._index_record(record)
            self._initialized = True
            return len(records)

    def _read_library(self) -> list[dict[str, Any]]:
        try:
            with self.library_path.open("r", encoding="utf-8") as file:
                payload = json.load(file)
        except (OSError, json.JSONDecodeError) as error:
            raise RuntimeError(
                f"Unable to load literature library at {self.library_path}: {error}"
            ) from error
        if not isinstance(payload, list):
            raise RuntimeError(
                f"Literature library root must be a JSON array: {self.library_path}"
            )
        records = [
            record
            for position, value in enumerate(payload)
            if (record := _normalize_library_record(value, position)) is not None
        ]
        if not records:
            raise RuntimeError(f"Literature library contains no valid records: {self.library_path}")
        return records

    def _index_record(self, record: Mapping[str, Any]) -> None:
        msg_id = record["msg_id"]
        for field, group_name in (
            ("domain", "domain"),
            ("topics", "topic"),
            ("authors", "author"),
        ):
            for value in record[field]:
                bucket = self._groups[group_name][value]
                if msg_id not in bucket:
                    bucket.append(msg_id)
        for group_name, value in (
            ("language", record["language"]),
            ("level", record["level"]),
        ):
            if value:
                bucket = self._groups[group_name][value]
                if msg_id not in bucket:
                    bucket.append(msg_id)

    def _match_record(self, incoming: Mapping[str, Any]) -> dict[str, Any] | None:
        msg_id = incoming.get("msg_id")
        if isinstance(msg_id, int) and not isinstance(msg_id, bool):
            match = self._by_message_id.get(msg_id)
            if match is not None:
                return match
        title = incoming.get("title")
        return self._by_title.get(_normalize(title)) if isinstance(title, str) else None

    async def group_upload(self, incoming: Mapping[str, Any]) -> dict[str, Any]:
        """Assign grouping facets to a live channel item without blocking the loop."""
        if not self._initialized:
            await self.initialize()
        async with self._lock:
            return await asyncio.to_thread(self._group_upload, dict(incoming))

    def _group_upload(self, incoming: dict[str, Any]) -> dict[str, Any]:
        title = incoming.get("title")
        title = title.strip() if isinstance(title, str) else ""
        caption = incoming.get("text")
        caption = caption if isinstance(caption, str) else ""
        extracted_text = incoming.get("extracted_text")
        extracted_text = extracted_text if isinstance(extracted_text, str) else ""
        filename = incoming.get("file_name")
        filename = filename if isinstance(filename, str) else ""
        searchable = " ".join((title, filename, caption, extracted_text)).strip()

        matched = self._match_record(incoming)
        candidates = [matched] if matched is not None else self._lexical_candidates(searchable)
        classifier_language = detect_language_and_script(filename, searchable)
        classifier_language = {
            "uz_latn": "uz",
            "en": "eng",
        }.get(classifier_language, classifier_language)
        subject = classify_mechanics_subject(filename, searchable)
        if matched is not None:
            domains = matched["domain"]
            topics = matched["topics"]
            level = matched["level"]
            authors = matched["authors"]
            language = matched["language"]
            subject = _subject_for_domains(domains) or subject
        else:
            domains = list(dict.fromkeys(
                domain for record in candidates for domain in record["domain"]
            ))
            topics = list(dict.fromkeys(
                topic
                for record in candidates
                for topic in record["topics"]
                if _normalize(topic) in _normalize(searchable)
            ))
            level_values = list(dict.fromkeys(
                record["level"] for record in candidates if record["level"]
            ))
            author_values = list(dict.fromkeys(
                author
                for record in candidates
                for author in record["authors"]
                if _normalize(author) in _normalize(searchable)
            ))
            level = level_values[0] if len(level_values) == 1 else None
            authors = author_values
            language = classifier_language
            subject = _subject_for_domains(domains) or subject

        result = {
            "msg_id": incoming.get("msg_id"),
            "title": title or filename or "Untitled channel post",
            "domain": domains,
            "topics": topics,
            "language": language,
            "level": level,
            "authors": authors,
            "subject_category": subject if subject in VALID_SUBJECTS else None,
            "matched_library_record": matched is not None,
        }
        msg_id = incoming.get("msg_id")
        if isinstance(msg_id, int) and not isinstance(msg_id, bool) and msg_id > 0:
            live_record = {
                "msg_id": msg_id,
                "title": result["title"],
                "language": language,
                "domain": domains,
                "topics": topics,
                "level": level,
                "authors": authors,
                "keywords": [],
            }
            self._by_message_id[msg_id] = live_record
            normalized_title = _normalize(live_record["title"])
            if normalized_title:
                self._by_title[normalized_title] = live_record
            self._records.append(live_record)
            self._index_record(live_record)
        return result

    def _lexical_candidates(self, searchable: str) -> list[dict[str, Any]]:
        source = _normalize(searchable)
        if not source:
            return []
        scored: list[tuple[int, dict[str, Any]]] = []
        for record in self._records:
            terms = [
                record["title"],
                *record["topics"],
                *record["keywords"],
                *record["domain"],
            ]
            score = sum(
                1
                for term in terms
                if (normalized_term := _normalize(term))
                and normalized_term in source
            )
            if score:
                scored.append((score, record))
        if not scored:
            return []
        top_score = max(score for score, _ in scored)
        return [record for score, record in scored if score == top_score][:10]

    async def snapshot(self) -> dict[str, dict[str, list[int]]]:
        """Return a detached JSON-serializable view of current groups."""
        if not self._initialized:
            await self.initialize()
        async with self._lock:
            return await asyncio.to_thread(
                lambda: {
                    name: {key: list(ids) for key, ids in groups.items()}
                    for name, groups in self._groups.items()
                }
            )

    async def relevant_records(
        self,
        query: str,
        *,
        limit: int = 3,
    ) -> list[dict[str, Any]]:
        """Return the best lexical matches for an AI answer's local book context."""
        if not self._initialized:
            await self.initialize()
        async with self._lock:
            return await asyncio.to_thread(self._relevant_records, query, limit)

    def _relevant_records(self, query: str, limit: int) -> list[dict[str, Any]]:
        query_terms = set(_normalize(query).split())
        query_terms = {term for term in query_terms if len(term) > 2}
        if not query_terms:
            return []

        scored: list[tuple[int, dict[str, Any]]] = []
        for record in self._records:
            searchable = _normalize(" ".join((
                record["title"],
                record["description"],
                *record["authors"],
                *record["topics"],
                *record["domain"],
                *record["keywords"],
            )))
            score = sum(term in searchable for term in query_terms)
            if score:
                scored.append((score, record))
        scored.sort(key=lambda item: item[0], reverse=True)
        return [
            {
                "title": record["title"],
                "authors": record["authors"],
                "year": record["year"],
                "language": record["language"],
                "topics": record["topics"],
                "description": record["description"][:500],
                "link": record["link"],
            }
            for _, record in scored[:max(0, min(limit, 5))]
        ]


library_grouping = LibraryGroupingService()
