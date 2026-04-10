from app.media.deduplication import find_matching_page, make_media_key, normalize_media_text
from app.notion.utils import NotionMediaRecord


def test_normalize_media_text_rules():
    assert normalize_media_text("  Fullmetal-Alchemist: Brotherhood  ") == "fullmetal alchemist brotherhood"
    assert normalize_media_text("A   B") == "a b"


def test_make_media_key_and_duplicate_match():
    candidates = [
        NotionMediaRecord(
            page_id="page_1",
            title="Dune",
            media_type="Movie",
            page_url="https://notion.so/page_1",
            raw_properties={},
        )
    ]

    match = find_matching_page(
        candidates,
        "movie",
        " dune ",
    )
    assert match is not None
    assert make_media_key("Movie", "Dune") == "movie|dune"
