from pathlib import Path

import pytest
from sqlalchemy.schema import CreateIndex, CreateTable
from sqlalchemy.dialects import postgresql

from database.literature import LiteratureBase, LiteratureItem
from scripts.seed_literature import load_records, normalize_record


DATASET_PATH = Path(__file__).resolve().parents[1] / "JSONLAR" / "library.json"


def test_dataset_records_validate_and_normalize_to_three_search_languages():
    records = load_records(DATASET_PATH)

    assert len(records) == 508
    assert {record["language"] for record in records} == {
        "uz",
        "eng",
        "ru",
        "other",
    }
    assert records[0]["keywords"].keys() == {"uz", "ru", "eng"}
    assert sum(record["year"] is None for record in records) == 111
    assert sum(record["pages"] is None for record in records) == 55
    assert all(record["authors"] is not None for record in records)


def test_missing_optional_values_are_null_safe_and_arrays_default_empty():
    record = normalize_record(
        {
            "msg_id": 999999,
            "link": "https://example.test/999999",
            "title": "Fluid mechanics",
            "language": "en",
            "year": None,
            "pages": None,
        },
        0,
    )

    assert record["language"] == "eng"
    assert record["year"] is None
    assert record["pages"] is None
    assert record["authors"] == []
    assert record["domain"] == []
    assert record["topics"] == []
    assert record["keywords"] == {}
    assert record["description_uz"] is None
    assert record["rating"] is None
    assert record["confidence"] is None


def test_invalid_required_and_out_of_range_values_fail_explicitly():
    with pytest.raises(ValueError, match="positive msg_id"):
        normalize_record({"msg_id": 0}, 3)

    with pytest.raises(ValueError, match="invalid pages"):
        normalize_record(
            {
                "msg_id": 11,
                "link": "https://example.test/11",
                "title": "Test",
                "language": "en",
                "pages": 0,
            },
            3,
        )


def test_postgresql_model_has_array_jsonb_search_and_facet_indexes():
    dialect = postgresql.dialect()
    table_sql = str(CreateTable(LiteratureItem.__table__).compile(dialect=dialect))
    index_sql = [
        str(CreateIndex(index).compile(dialect=dialect))
        for index in LiteratureItem.__table__.indexes
    ]

    assert "JSONB" in table_sql
    assert "TEXT[]" in table_sql
    assert "GENERATED ALWAYS" in table_sql
    assert len(LiteratureBase.metadata.tables) == 1
    assert any("gin_trgm_ops" in statement for statement in index_sql)
    assert any("search_vector" in statement for statement in index_sql)
