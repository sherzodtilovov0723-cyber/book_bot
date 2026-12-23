import pytest

from services.program_utils import parse_program_links


def test_parse_program_links_supports_named_and_unnamed_links():
    assert parse_program_links(
        "Rasmiy sayt | https://example.com\nhttps://docs.example.com"
    ) == [
        ("Rasmiy sayt", "https://example.com"),
        ("Havola 2", "https://docs.example.com"),
    ]


@pytest.mark.parametrize("link", ["example.com", "ftp://example.com", "https:///missing-host"])
def test_parse_program_links_rejects_non_http_or_invalid_urls(link: str):
    with pytest.raises(ValueError):
        parse_program_links(link)
