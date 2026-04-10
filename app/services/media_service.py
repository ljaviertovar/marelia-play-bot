from __future__ import annotations

import html
import logging
from dataclasses import dataclass
from typing import Protocol

from app.media.deduplication import find_matching_page
from app.notion.client import NotionClient

logger = logging.getLogger(__name__)

SUPPORTED_TYPES = ("anime", "serie", "movie")


class TelegramGateway(Protocol):
    async def send_message(self, chat_id: int, text: str) -> None: ...


@dataclass
class ProcessResult:
    message: str


class MediaService:
    def __init__(
        self,
        notion_client: NotionClient | None,
        *,
        dry_run: bool,
        contact_name: str,
    ) -> None:
        self._notion = notion_client
        self._dry_run = dry_run
        self._contact_name = contact_name
        self._pending_input_mode: dict[int, str] = {}

    def is_waiting_for_title(self, chat_id: int) -> bool:
        return chat_id in self._pending_input_mode

    def get_pending_type(self, chat_id: int) -> str | None:
        return self._pending_input_mode.get(chat_id)

    def start_title_mode(self, chat_id: int, item_type: str) -> None:
        self._pending_input_mode[chat_id] = item_type

    def clear_input_mode(self, chat_id: int) -> None:
        self._pending_input_mode.pop(chat_id, None)

    async def process_add_request(
        self,
        *,
        chat_id: int,
        item_type: str,
        title: str | None,
    ) -> ProcessResult:
        if item_type not in SUPPORTED_TYPES:
            raise ValueError(f"Unsupported media type: {item_type}")
        self.clear_input_mode(chat_id)
        return ProcessResult(message=f"Hola {html.escape(self._contact_name)}")

    async def process_pending_title(self, *, chat_id: int, title: str) -> ProcessResult:
        self.clear_input_mode(chat_id)
        return ProcessResult(message=f"Hola {html.escape(self._contact_name)}")

    async def _upsert_media(self, *, chat_id: int, item_type: str, title: str) -> ProcessResult:
        clean_title = title.strip()
        logger.info("Processing %s request [chat_id=%s, title=%r]", item_type, chat_id, clean_title)

        matches = await self._notion.search_by_title(clean_title)
        duplicate = find_matching_page(matches, item_type.capitalize(), clean_title)
        if duplicate:
            return ProcessResult(
                message=(
                    f"📚 {html.escape(self._contact_name)}, {self._label(item_type)} "
                    f"<b>{html.escape(clean_title)}</b> is already in Notion."
                )
            )

        if self._dry_run:
            return ProcessResult(
                message=(
                    f"🧪 DRY RUN\n\n"
                    f"I would create {self._label(item_type)} <b>{html.escape(clean_title)}</b> in Notion."
                )
            )

        page_id = await self._notion.create_media_page(clean_title, item_type)
        return ProcessResult(
            message=(
                f"✅ {self._label(item_type).capitalize()} <b>{html.escape(clean_title)}</b> added to Notion.\n"
                f"<code>{html.escape(page_id)}</code>"
            )
        )

    def _label(self, item_type: str) -> str:
        labels = {
            "anime": "anime",
            "serie": "series entry",
            "movie": "movie",
        }
        return labels[item_type]
