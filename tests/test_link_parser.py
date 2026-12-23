from types import SimpleNamespace

from services.link_parser import extract_link_contexts


def test_extracts_url_with_short_surrounding_context_and_strips_punctuation():
    text = "Manual available at https://example.com/guide. Read before class."

    assert extract_link_contexts(text) == [
        {
            "url": "https://example.com/guide",
            "context": "Manual available at Read before class.",
        }
    ]


def test_extracts_hidden_entity_url_using_utf16_offsets():
    text = "📚 Open the resource"
    visible_link_start = text.index("Open")
    utf16_offset = len(text[:visible_link_start].encode("utf-16-le")) // 2
    entity = SimpleNamespace(
        url="https://example.com/book",
        offset=utf16_offset,
        length=len("Open the resource"),
    )

    assert extract_link_contexts(text, [entity]) == [
        {"url": "https://example.com/book", "context": "📚 Open the resource"}
    ]


def test_deduplicates_urls_and_keeps_first_context():
    text = "Open https://example.com now\nAgain https://example.com later"

    assert extract_link_contexts(text) == [
        {"url": "https://example.com", "context": "Open now"}
    ]
