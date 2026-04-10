from __future__ import annotations

import html
import logging
from dataclasses import dataclass
from typing import Protocol

from app.notion.client import NotionAPIError, NotionClient, NotionPageResult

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
        telegram_client: TelegramGateway,
        dry_run: bool,
        contact_name: str,
    ) -> None:
        self._notion = notion_client
        self._telegram = telegram_client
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
        if title is None or not title.strip():
            self.start_title_mode(chat_id, item_type)
            return ProcessResult(message=self._prompt_for_title(item_type))

        self.clear_input_mode(chat_id)
        return await self._save_media(chat_id=chat_id, item_type=item_type, title=title)

    async def process_pending_title(self, *, chat_id: int, title: str) -> ProcessResult:
        item_type = self.get_pending_type(chat_id)
        self.clear_input_mode(chat_id)

        if item_type is None:
            return ProcessResult(message=self._idle_message())

        return await self._save_media(chat_id=chat_id, item_type=item_type, title=title)

    async def _save_media(self, *, chat_id: int, item_type: str, title: str) -> ProcessResult:
        clean_title = title.strip()
        logger.info("Processing %s request [chat_id=%s, title=%r]", item_type, chat_id, clean_title)

        if not clean_title:
            self.start_title_mode(chat_id, item_type)
            return ProcessResult(message=self._prompt_for_title(item_type))

        await self._telegram.send_message(chat_id, self._progress_message(item_type, clean_title))

        if self._notion is None:
            return ProcessResult(message=self._notion_not_ready_message())

        if self._dry_run:
            return ProcessResult(
                message=(
                    f"🧪 Done! {html.escape(self._contact_name)}\n\n"
                    f"I'd get <b>{html.escape(clean_title)}</b> ready in your {html.escape(self._collection_label(item_type))} list."
                )
            )

        try:
            result = await self._notion.save_media_page(clean_title, item_type)
        except ValueError:
            return ProcessResult(message=self._database_not_ready_message(item_type))
        except NotionAPIError as exc:
            logger.warning("Notion save failed for %s: %s", item_type, exc)
            return ProcessResult(message=self._notion_error_message(exc))

        return ProcessResult(message=self._success_message(item_type, clean_title, result))

    def _prompt_for_title(self, item_type: str) -> str:
        return (
            f"😉 Got it! {html.escape(self._contact_name)}.\n\n"
            f"Now send me the {self._icon(item_type)} {html.escape(self._label(item_type))} title."
        )

    def _progress_message(self, item_type: str, title: str) -> str:
        return (
            f"⏳ I'm getting <b>{html.escape(title)}</b> ready for you now...\n\n"
            f"Give me a moment while I look for it, prepare the {html.escape(self._label(item_type))} page, and save everything to Notion."
        )

    def _success_message(self, item_type: str, title: str, result: NotionPageResult) -> str:
        if result.existed:
            intro = (
                f"{self._icon(item_type)} <b>{html.escape(title)}</b> is already in your "
                f"{html.escape(self._collection_label(item_type).capitalize())} List.\n"
                "I've refreshed the template and completed the available details."
            )
        else:
            intro = (
                f"{self._icon(item_type)} I've added <b>{html.escape(title)}</b> to your "
                f"{html.escape(self._collection_label(item_type).capitalize())} List."
            )

        link_line = ""
        if result.page_url:
            link_line = f'\n<a href="{html.escape(result.page_url)}">🔗 Open in Notion</a>'

        return (
            f"✅ Done! {html.escape(self._contact_name)}\n\n"
            f"{intro}{link_line}"
        )

    def _idle_message(self) -> str:
        return (
            f"👋 Hi {html.escape(self._contact_name)}.\n\n"
            "Send <code>/addanime</code>, <code>/addserie</code>, or <code>/addmovie</code>, and then send me the title."
        )

    def _notion_not_ready_message(self) -> str:
        return "⚠️ I can't save this right now because the Notion connection is not ready yet."

    def _database_not_ready_message(self, item_type: str) -> str:
        return (
            f"⚠️ I can't save {html.escape(self._label(item_type))} entries yet because that Notion list is not ready."
        )

    def _notion_error_message(self, exc: NotionAPIError) -> str:
        detail = html.escape(str(exc))
        return f"⚠️ I couldn't save this in Notion.\n\n<code>{detail}</code>"

    def _label(self, item_type: str) -> str:
        labels = {
            "anime": "anime",
            "serie": "series",
            "movie": "movie",
        }
        return labels[item_type]

    def _collection_label(self, item_type: str) -> str:
        labels = {
            "anime": "anime",
            "serie": "series",
            "movie": "movie",
        }
        return labels[item_type]

    def _icon(self, item_type: str) -> str:
        icons = {
            "anime": "🍥",
            "serie": "📺",
            "movie": "🎬",
        }
        return icons[item_type]
