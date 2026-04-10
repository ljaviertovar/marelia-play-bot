import asyncio

from app.notion.client import NotionPageResult
from app.services.media_service import MediaService


class _FakeNotionClient:
    def __init__(self, *, existed: bool = False):
        self.existed = existed
        self.saved: list[tuple[str, str]] = []

    async def save_media_page(self, title: str, item_type: str) -> NotionPageResult:
        self.saved.append((title, item_type))
        return NotionPageResult(
            page_id="page-123",
            page_url="https://notion.so/page-123",
            existed=self.existed,
            template_applied=True,
        )


class _FakeTelegramClient:
    def __init__(self) -> None:
        self.messages: list[tuple[int, str]] = []

    async def send_message(self, chat_id: int, text: str) -> None:
        self.messages.append((chat_id, text))


def test_process_add_request_without_title_enters_prompt_mode():
    service = MediaService(
        _FakeNotionClient(),
        telegram_client=_FakeTelegramClient(),
        dry_run=False,
        contact_name="Marelia",
    )

    result = asyncio.run(
        service.process_add_request(chat_id=10, item_type="anime", title=None)
    )

    assert "Now send me the anime title" in result.message
    assert service.is_waiting_for_title(10) is True


def test_process_add_request_detects_duplicate():
    telegram = _FakeTelegramClient()
    service = MediaService(
        _FakeNotionClient(existed=True),
        telegram_client=telegram,
        dry_run=False,
        contact_name="Marelia",
    )

    result = asyncio.run(
        service.process_add_request(chat_id=10, item_type="movie", title="Dune")
    )

    assert "already in your Movie List" in result.message
    assert telegram.messages
    assert "getting <b>Dune</b> ready" in telegram.messages[0][1]


def test_process_add_request_creates_page():
    notion = _FakeNotionClient()
    telegram = _FakeTelegramClient()
    service = MediaService(
        notion,
        telegram_client=telegram,
        dry_run=False,
        contact_name="Marelia",
    )

    result = asyncio.run(
        service.process_add_request(chat_id=10, item_type="serie", title="Dark")
    )

    assert "I've added <b>Dark</b> to your Series List" in result.message
    assert "🔗 Open in Notion" in result.message
    assert notion.saved == [("Dark", "serie")]
    assert telegram.messages
