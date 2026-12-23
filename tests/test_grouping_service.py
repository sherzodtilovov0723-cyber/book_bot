import asyncio
import json
from pathlib import Path

import pytest

from services.grouping_service import LibraryGroupingService


def _write_library(path: Path, records: list[dict]) -> None:
    path.write_text(json.dumps(records, ensure_ascii=False), encoding="utf-8")


def test_library_initialization_builds_all_facets(tmp_path):
    library_path = tmp_path / "library.json"
    _write_library(
        library_path,
        [
            {
                "msg_id": 42,
                "title": "Gidravlika",
                "authors": ["A. Author"],
                "language": "ru",
                "domain": ["suyuqlik_gaz"],
                "topics": ["gidrostatika"],
                "level": "bakalavr",
                "keywords": {"uz": ["bosim"], "ru": ["давление"], "en": ["pressure"]},
            }
        ],
    )
    service = LibraryGroupingService(library_path)

    async def run():
        assert await service.initialize() == 1
        return await service.snapshot()

    groups = asyncio.run(run())

    assert groups["domain"]["suyuqlik_gaz"] == [42]
    assert groups["topic"]["gidrostatika"] == [42]
    assert groups["language"]["ru"] == [42]
    assert groups["level"]["bakalavr"] == [42]
    assert groups["author"]["A. Author"] == [42]


def test_project_library_is_loaded_and_grouped_on_demand():
    service = LibraryGroupingService()

    async def run():
        loaded_count = await service.initialize()
        groups = await service.snapshot()
        return loaded_count, groups

    loaded_count, groups = asyncio.run(run())

    assert loaded_count == 508
    assert groups["language"]["ru"]
    assert groups["language"]["eng"]
    assert groups["language"]["uz"]
    assert "suyuqlik_gaz" in groups["domain"]


def test_relevant_records_searches_library_metadata(tmp_path):
    library_path = tmp_path / "library.json"
    _write_library(
        library_path,
        [
            {
                "msg_id": 42,
                "title": "Gidravlika asoslari",
                "authors": ["A. Author"],
                "year": 2020,
                "pages": 120,
                "language": "uz",
                "domain": ["suyuqlik_gaz"],
                "topics": ["gidrostatika"],
                "level": "bakalavr",
                "link": "https://example.test/book",
                "description_uz": "Suyuqliklar bosimi va oqimi haqida.",
                "keywords": {"uz": ["bosim"]},
            }
        ],
    )
    service = LibraryGroupingService(library_path)

    records = asyncio.run(service.relevant_records("gidrostatika bosim"))

    assert records == [
        {
            "title": "Gidravlika asoslari",
            "authors": ["A. Author"],
            "year": 2020,
            "language": "uz",
            "topics": ["gidrostatika"],
            "description": "Suyuqliklar bosimi va oqimi haqida.",
            "link": "https://example.test/book",
        }
    ]


def test_exact_library_upload_match_returns_source_metadata_and_groups(tmp_path):
    library_path = tmp_path / "library.json"
    _write_library(
        library_path,
        [
            {
                "msg_id": 42,
                "title": "Gidravlika",
                "authors": ["A. Author"],
                "language": "ru",
                "domain": ["suyuqlik_gaz"],
                "topics": ["gidrostatika"],
                "level": "bakalavr",
            }
        ],
    )
    service = LibraryGroupingService(library_path)

    result = asyncio.run(
        service.group_upload(
            {
                "msg_id": 42,
                "title": "Gidravlika",
                "text": "Darslik",
                "file_name": "gidravlika.pdf",
            }
        )
    )

    assert result["matched_library_record"] is True
    assert result["domain"] == ["suyuqlik_gaz"]
    assert result["topics"] == ["gidrostatika"]
    assert result["language"] == "ru"
    assert result["level"] == "bakalavr"
    assert result["subject_category"] == "Fluid & Gas Mechanics"


def test_live_upload_is_added_to_memory_groups_without_editing_source_json(tmp_path):
    library_path = tmp_path / "library.json"
    _write_library(library_path, [])
    service = LibraryGroupingService(library_path)
    _write_library(
        library_path,
        [
            {
                "msg_id": 7,
                "title": "Fluid mechanics",
                "authors": [],
                "language": "en",
                "domain": ["suyuqlik_gaz"],
                "topics": ["surface tension"],
                "level": "bakalavr",
            }
        ],
    )
    original_json = library_path.read_text(encoding="utf-8")

    result = asyncio.run(
        service.group_upload(
            {
                "msg_id": 99,
                "title": "New fluid mechanics guide",
                "text": "surface tension",
                "file_name": "new-guide.pdf",
            }
        )
    )
    groups = asyncio.run(service.snapshot())

    assert result["matched_library_record"] is False
    assert result["domain"] == ["suyuqlik_gaz"]
    assert 99 in groups["domain"]["suyuqlik_gaz"]
    assert library_path.read_text(encoding="utf-8") == original_json


def test_invalid_library_root_fails_with_path_context(tmp_path):
    library_path = tmp_path / "library.json"
    library_path.write_text("{broken", encoding="utf-8")
    service = LibraryGroupingService(library_path)

    with pytest.raises(RuntimeError, match="Unable to load literature library"):
        asyncio.run(service.initialize())
