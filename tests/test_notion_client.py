import asyncio

from app.notion.client import NotionClient
from app.notion.utils import NotionMediaRecord


def _make_client() -> NotionClient:
    client = NotionClient(
        "token",
        anime_database_id="db-anime",
        serie_database_id=None,
        movie_database_id=None,
        anime_template_id="tpl-anime",
        serie_template_id=None,
        movie_template_id=None,
    )
    client._database_properties["anime"] = {  # type: ignore[attr-defined]
        "Name": {"type": "title"},
        "Status": {"type": "status"},
        "Score": {"type": "status"},
    }
    return client


def test_build_properties_sets_default_status_and_score_for_new_page():
    client = _make_client()

    properties = asyncio.run(
        client._build_properties("anime", "Naruto", existing_page=None)  # type: ignore[attr-defined]
    )

    assert properties["Name"]["title"][0]["text"]["content"] == "Naruto"
    assert properties["Status"] == {"status": {"name": "To Watch"}}
    assert properties["Score"] == {"status": {"name": "TBD"}}


def test_build_properties_only_fills_empty_status_and_score_for_existing_page():
    client = _make_client()
    existing = NotionMediaRecord(
        page_id="page-1",
        title="Naruto",
        media_type="Anime",
        page_url="https://notion.so/page-1",
        raw_properties={
            "Status": {"type": "status", "status": None},
            "Score": {"type": "status", "status": {"name": "Completed"}},
        },
    )

    properties = asyncio.run(
        client._build_properties("anime", "Naruto", existing_page=existing)  # type: ignore[attr-defined]
    )

    assert properties["Status"] == {"status": {"name": "To Watch"}}
    assert "Score" not in properties
