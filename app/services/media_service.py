from __future__ import annotations

import html
import logging
from dataclasses import dataclass, field
from typing import Protocol

from app.media.anilist import AniListClient, AniListMedia
from app.notion.client import MediaEnrichment, NotionAPIError, NotionClient, NotionPageResult

logger = logging.getLogger(__name__)

SUPPORTED_TYPES = ("anime", "serie", "movie")

# Maximum number of synonym options shown in confirmation message
_MAX_SYNONYMS = 10


class TelegramGateway(Protocol):
    async def send_message(self, chat_id: int, text: str) -> None: ...


@dataclass
class ProcessResult:
    message: str


@dataclass
class _ConfirmationState:
    item_type: str
    original_title: str
    api_media: AniListMedia
    options: list[str] = field(default_factory=list)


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
        self._pending_confirmation: dict[int, _ConfirmationState] = {}
        self._anilist = AniListClient()

    def is_waiting_for_title(self, chat_id: int) -> bool:
        return chat_id in self._pending_input_mode

    def is_waiting_for_confirmation(self, chat_id: int) -> bool:
        return chat_id in self._pending_confirmation

    def get_pending_type(self, chat_id: int) -> str | None:
        return self._pending_input_mode.get(chat_id)

    def start_title_mode(self, chat_id: int, item_type: str) -> None:
        self._pending_input_mode[chat_id] = item_type

    def clear_all_pending(self, chat_id: int) -> None:
        self._pending_input_mode.pop(chat_id, None)
        self._pending_confirmation.pop(chat_id, None)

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
        self.clear_all_pending(chat_id)
        if title is None or not title.strip():
            self.start_title_mode(chat_id, item_type)
            return ProcessResult(message=self._prompt_for_title(item_type))

        return await self._save_media(chat_id=chat_id, item_type=item_type, title=title)

    async def process_pending_title(self, *, chat_id: int, title: str) -> ProcessResult:
        item_type = self.get_pending_type(chat_id)
        self.clear_input_mode(chat_id)

        if item_type is None:
            return ProcessResult(message=self._idle_message())

        return await self._save_media(chat_id=chat_id, item_type=item_type, title=title)

    async def process_confirmation(self, *, chat_id: int, choice_text: str) -> ProcessResult:
        state = self._pending_confirmation.pop(chat_id, None)
        if state is None:
            return ProcessResult(message=self._idle_message())

        text = choice_text.strip()

        if text.lower() in {"/cancel", "cancel"}:
            return ProcessResult(
                message=(
                    f"❌ Cancelled. Send <code>/addanime</code> again whenever you're ready, "
                    f"{html.escape(self._contact_name)}."
                )
            )

        if not text.isdigit() or not (1 <= int(text) <= len(state.options)):
            self._pending_confirmation[chat_id] = state
            return ProcessResult(
                message=(
                    f"⚠️ Please reply with a number between 1 and {len(state.options)}, "
                    f"or send /cancel to abort."
                )
            )

        chosen_title = state.options[int(text) - 1]
        logger.info(
            "Confirmation choice [chat_id=%s]: %r → re-searching as %r",
            chat_id, state.original_title, chosen_title,
        )

        await self._telegram.send_message(
            chat_id, self._searching_message(chosen_title)
        )

        anilist_media = await self._anilist.search_anime(chosen_title)

        if anilist_media is not None and not self._titles_match(chosen_title, anilist_media):
            options = self._build_confirmation_options(anilist_media)
            self._pending_confirmation[chat_id] = _ConfirmationState(
                item_type=state.item_type,
                original_title=chosen_title,
                api_media=anilist_media,
                options=options,
            )
            return ProcessResult(
                message=self._confirmation_message(chosen_title, anilist_media, options)
            )

        enrichment = self._build_enrichment(anilist_media) if anilist_media else None
        await self._telegram.send_message(
            chat_id, self._progress_message(state.item_type, chosen_title)
        )

        return await self._do_notion_save(
            chat_id=chat_id,
            item_type=state.item_type,
            title=chosen_title,
            enrichment=enrichment,
        )

    async def _save_media(self, *, chat_id: int, item_type: str, title: str) -> ProcessResult:
        clean_title = title.strip()
        logger.info("Processing %s request [chat_id=%s, title=%r]", item_type, chat_id, clean_title)

        if not clean_title:
            self.start_title_mode(chat_id, item_type)
            return ProcessResult(message=self._prompt_for_title(item_type))

        enrichment: MediaEnrichment | None = None

        if item_type == "anime":
            await self._telegram.send_message(chat_id, self._searching_message(clean_title))
            anilist_media = await self._anilist.search_anime(clean_title)

            if anilist_media is not None:
                if not self._titles_match(clean_title, anilist_media):
                    options = self._build_confirmation_options(anilist_media)
                    self._pending_confirmation[chat_id] = _ConfirmationState(
                        item_type=item_type,
                        original_title=clean_title,
                        api_media=anilist_media,
                        options=options,
                    )
                    return ProcessResult(
                        message=self._confirmation_message(clean_title, anilist_media, options)
                    )
                enrichment = self._build_enrichment(anilist_media)
            await self._telegram.send_message(chat_id, self._progress_message(item_type, clean_title))
        else:
            await self._telegram.send_message(chat_id, self._progress_message(item_type, clean_title))

        return await self._do_notion_save(
            chat_id=chat_id, item_type=item_type, title=clean_title, enrichment=enrichment
        )

    async def _do_notion_save(
        self,
        *,
        chat_id: int,
        item_type: str,
        title: str,
        enrichment: MediaEnrichment | None,
    ) -> ProcessResult:
        if self._notion is None:
            return ProcessResult(message=self._notion_not_ready_message())

        if self._dry_run:
            return ProcessResult(
                message=(
                    f"🧪 Done! {html.escape(self._contact_name)}\n\n"
                    f"I'd get <b>{html.escape(title)}</b> ready in your "
                    f"{html.escape(self._collection_label(item_type))} list."
                )
            )

        try:
            result = await self._notion.save_media_page(
                title, item_type, enrichment=enrichment
            )
        except ValueError:
            return ProcessResult(message=self._database_not_ready_message(item_type))
        except NotionAPIError as exc:
            logger.warning("Notion save failed for %s: %s", item_type, exc)
            return ProcessResult(message=self._notion_error_message(exc))

        return ProcessResult(message=self._success_message(item_type, title, result))

    @staticmethod
    def _build_enrichment(media: AniListMedia) -> MediaEnrichment:
        return MediaEnrichment(
            cover_url=media.cover_image_url,
            description=media.description,
            genres=media.genres or None,
            format_name=media.format,
            site_url=media.site_url,
        )

    @staticmethod
    def _titles_match(user_title: str, media: AniListMedia) -> bool:
        normalized = user_title.strip().lower()
        return (
            normalized == (media.romaji or "").lower()
            or normalized == (media.english or "").lower()
        )

    @staticmethod
    def _build_confirmation_options(media: AniListMedia) -> list[str]:
        seen: set[str] = set()
        options: list[str] = []
        for candidate in [media.display_title, media.romaji] + (media.synonyms or []):
            key = candidate.strip().lower()
            if candidate.strip() and key not in seen:
                seen.add(key)
                options.append(candidate.strip())
            if len(options) >= _MAX_SYNONYMS:
                break
        return options

    def _prompt_for_title(self, item_type: str) -> str:
        return (
            f"😉 Got it! {html.escape(self._contact_name)}.\n\n"
            f"Now send me the {self._icon(item_type)} {html.escape(self._label(item_type))} title."
        )

    def _searching_message(self, title: str) -> str:
        return f"🔍 Looking up <b>{html.escape(title)}</b> on AniList..."

    def _confirmation_message(
        self, original: str, media: AniListMedia, options: list[str]
    ) -> str:
        lines = [
            f"🔍 I searched for <b>{html.escape(original)}</b> and found:",
            f"<b>{html.escape(media.display_title)}</b>",
            "",
            "That doesn't look like an exact match. Which title should I save?",
            "",
        ]
        for i, opt in enumerate(options, 1):
            lines.append(f"{i}. {html.escape(opt)}")
        lines.append("")
        lines.append("Reply with the number, or /cancel to abort.")
        return "\n".join(lines)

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
