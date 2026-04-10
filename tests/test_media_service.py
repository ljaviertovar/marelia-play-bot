import asyncio

from app.notion.utils import NotionMediaRecord
from app.services.media_service import MediaService


class _FakeNotionClient:
    def __init__(self, matches=None):
        self.matches = matches or []
        self.created: list[tuple[str, str]] = []

    async def search_by_title(self, title: str):
        return self.matches

    async def create_media_page(self, title: str, item_type: str) -> str:
        self.created.append((title, item_type))
        return "page-123"


def test_process_add_request_without_title_enters_prompt_mode():
    service = MediaService(_FakeNotionClient(), dry_run=False, contact_name="Marelia")

    result = asyncio.run(
        service.process_add_request(chat_id=10, item_type="anime", title=None)
    )

    assert "Send me the anime title" in result.message
    assert service.is_waiting_for_title(10) is True


def test_process_add_request_detects_duplicate():
    service = MediaService(
        _FakeNotionClient(
            matches=[
                NotionMediaRecord(page_id="1", title="Dune", media_type="Movie"),
            ]
        ),
        dry_run=False,
        contact_name="Marelia",
    )

    result = asyncio.run(
        service.process_add_request(chat_id=10, item_type="movie", title="Dune")
    )

    assert "already in Notion" in result.message


def test_process_add_request_creates_page():
    notion = _FakeNotionClient()
    service = MediaService(notion, dry_run=False, contact_name="Marelia")

    result = asyncio.run(
        service.process_add_request(chat_id=10, item_type="serie", title="Dark")
    )

    assert "added to Notion" in result.message
    assert notion.created == [("Dark", "serie")]
