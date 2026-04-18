from __future__ import annotations

import html
import logging
import re
from dataclasses import dataclass, field
from typing import Protocol

from app.media.anilist import AniListClient, AniListMedia, AniListResult
from app.media.omdb import OmdbClient, OmdbMovie
from app.media.tvmaze import TvMazeClient, TvMazeShow
from app.notion.client import MediaEnrichment, NotionAPIError, NotionClient, NotionPageResult

logger = logging.getLogger(__name__)

SUPPORTED_TYPES = ("anime", "serie", "movie")

# Maximum options shown when listing / confirming results
_MAX_OPTIONS = 15

_YEAR_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")


def _parse_title_and_year(user_input: str) -> tuple[str, int | None]:
    """Extract a 4-digit year from user input and return (title, year).

    E.g. 'Project Hail Mary 2026' → ('Project Hail Mary', 2026)
    """
    match = _YEAR_RE.search(user_input)
    if match:
        year = int(match.group(1))
        title = (user_input[: match.start()] + user_input[match.end() :]).strip()
        return title, year
    return user_input.strip(), None


class TelegramGateway(Protocol):
    async def send_message(self, chat_id: int, text: str) -> None: ...


@dataclass
class ProcessResult:
    message: str


@dataclass
class _SelectionState:
    """Waiting for user to pick from the initial Page-list results."""
    item_type: str
    options: list[AniListResult] = field(default_factory=list)


@dataclass
class _SerieSelectionState:
    """Waiting for user to pick a TVMaze show from search results."""
    options: list[TvMazeShow] = field(default_factory=list)


@dataclass
class _ConfirmationState:
    """Waiting for user to confirm/pick when a Media result doesn't match exactly."""
    item_type: str
    searched_romaji: str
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
        omdb_api_key: str | None = None,
    ) -> None:
        self._notion = notion_client
        self._telegram = telegram_client
        self._dry_run = dry_run
        self._contact_name = contact_name
        self._pending_input_mode: dict[int, str] = {}
        self._pending_selection: dict[int, _SelectionState] = {}
        self._pending_confirmation: dict[int, _ConfirmationState] = {}
        self._pending_serie_selection: dict[int, _SerieSelectionState] = {}
        self._anilist = AniListClient()
        self._omdb = OmdbClient(omdb_api_key) if omdb_api_key else None
        self._tvmaze = TvMazeClient()

    def is_waiting_for_title(self, chat_id: int) -> bool:
        return chat_id in self._pending_input_mode

    def is_waiting_for_selection(self, chat_id: int) -> bool:
        return chat_id in self._pending_selection or chat_id in self._pending_serie_selection

    def is_waiting_for_confirmation(self, chat_id: int) -> bool:
        return chat_id in self._pending_confirmation

    def get_pending_type(self, chat_id: int) -> str | None:
        return self._pending_input_mode.get(chat_id)

    def start_title_mode(self, chat_id: int, item_type: str) -> None:
        self._pending_input_mode[chat_id] = item_type

    def clear_all_pending(self, chat_id: int) -> None:
        self._pending_input_mode.pop(chat_id, None)
        self._pending_selection.pop(chat_id, None)
        self._pending_confirmation.pop(chat_id, None)
        self._pending_serie_selection.pop(chat_id, None)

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
        # --- Serie selection: user picks from TVMaze results ---
        if chat_id in self._pending_serie_selection:
            return await self._handle_serie_selection_choice(chat_id, choice_text)
        # --- Phase 1: user picks from the initial Page-list ---
        if chat_id in self._pending_selection:
            return await self._handle_selection_choice(chat_id, choice_text)
        # --- Phase 2: user resolves a Media-match mismatch ---
        if chat_id in self._pending_confirmation:
            return await self._handle_confirmation_choice(chat_id, choice_text)
        return ProcessResult(message=self._idle_message())

    async def _handle_serie_selection_choice(self, chat_id: int, choice_text: str) -> ProcessResult:
        state = self._pending_serie_selection.pop(chat_id)
        text = choice_text.strip()

        if text.lower() in {"/cancel", "cancel"}:
            return self._cancelled_message()

        if not text.isdigit() or not (1 <= int(text) <= len(state.options)):
            self._pending_serie_selection[chat_id] = state
            return ProcessResult(
                message=f"⚠️ Reply with a number between 1 and {len(state.options)}, or /cancel."
            )

        chosen = state.options[int(text) - 1]
        logger.info(
            "Serie selection choice [chat_id=%s]: #%s → %r",
            chat_id, text, chosen.title,
        )
        enrichment = self._build_serie_enrichment(chosen)
        await self._telegram.send_message(chat_id, self._progress_message("serie", chosen.title))
        return await self._do_notion_save(
            chat_id=chat_id, item_type="serie", title=chosen.title, enrichment=enrichment
        )

    async def _handle_selection_choice(self, chat_id: int, choice_text: str) -> ProcessResult:
        state = self._pending_selection.pop(chat_id)
        text = choice_text.strip()

        if text.lower() in {"/cancel", "cancel"}:
            return self._cancelled_message()

        if not text.isdigit() or not (1 <= int(text) <= len(state.options)):
            self._pending_selection[chat_id] = state
            return ProcessResult(
                message=f"⚠️ Reply with a number between 1 and {len(state.options)}, or /cancel."
            )

        chosen = state.options[int(text) - 1]
        logger.info(
            "Selection choice [chat_id=%s]: #%s → %r (romaji: %r)",
            chat_id, text, chosen.display_title, chosen.romaji,
        )
        return await self._fetch_media_and_save(chat_id, state.item_type, chosen.romaji)

    async def _handle_confirmation_choice(self, chat_id: int, choice_text: str) -> ProcessResult:
        state = self._pending_confirmation.pop(chat_id)
        text = choice_text.strip()

        if text.lower() in {"/cancel", "cancel"}:
            return self._cancelled_message()

        if not text.isdigit() or not (1 <= int(text) <= len(state.options)):
            self._pending_confirmation[chat_id] = state
            return ProcessResult(
                message=f"⚠️ Reply with a number between 1 and {len(state.options)}, or /cancel."
            )

        chosen_title = state.options[int(text) - 1]
        logger.info(
            "Confirmation choice [chat_id=%s]: %r → re-searching as %r",
            chat_id, state.searched_romaji, chosen_title,
        )
        return await self._fetch_media_and_save(chat_id, state.item_type, chosen_title)

    async def _fetch_media_and_save(
        self, chat_id: int, item_type: str, romaji: str
    ) -> ProcessResult:
        """Search AniList Media by romaji; loop back to confirmation if still no exact match."""
        await self._telegram.send_message(chat_id, self._searching_message(romaji, item_type))

        anilist_media = await self._anilist.search_anime(romaji)

        if anilist_media is not None and not self._titles_match(romaji, anilist_media):
            options = self._build_match_options(anilist_media)
            self._pending_confirmation[chat_id] = _ConfirmationState(
                item_type=item_type,
                searched_romaji=romaji,
                api_media=anilist_media,
                options=options,
            )
            return ProcessResult(
                message=self._confirmation_message(romaji, anilist_media, options)
            )

        enrichment = self._build_enrichment(anilist_media) if anilist_media else None
        await self._telegram.send_message(chat_id, self._progress_message(item_type, romaji))
        return await self._do_notion_save(
            chat_id=chat_id, item_type=item_type, title=romaji, enrichment=enrichment
        )

    async def _save_media(self, *, chat_id: int, item_type: str, title: str) -> ProcessResult:
        clean_title = title.strip()
        logger.info("Processing %s request [chat_id=%s, title=%r]", item_type, chat_id, clean_title)

        if not clean_title:
            self.start_title_mode(chat_id, item_type)
            return ProcessResult(message=self._prompt_for_title(item_type))

        if item_type == "anime":
            await self._telegram.send_message(chat_id, self._searching_message(clean_title, item_type))
            results = await self._anilist.search_anime_list(clean_title)

            if results:
                capped = results[:_MAX_OPTIONS]
                self._pending_selection[chat_id] = _SelectionState(
                    item_type=item_type,
                    options=capped,
                )
                return ProcessResult(message=self._selection_message(clean_title, capped))

            # No results from list — fall through to save without enrichment
            await self._telegram.send_message(chat_id, self._progress_message(item_type, clean_title))
        elif item_type == "movie":
            return await self._save_movie(chat_id=chat_id, raw_input=clean_title)
        elif item_type == "serie":
            return await self._save_serie(chat_id=chat_id, raw_input=clean_title)
        else:
            await self._telegram.send_message(chat_id, self._progress_message(item_type, clean_title))

        return await self._do_notion_save(
            chat_id=chat_id, item_type=item_type, title=clean_title, enrichment=None
        )

    async def _save_serie(self, *, chat_id: int, raw_input: str) -> ProcessResult:
        title, year = _parse_title_and_year(raw_input)
        logger.info(
            "Serie search [chat_id=%s, title=%r, year=%s]", chat_id, title, year
        )

        await self._telegram.send_message(chat_id, self._searching_message(title, "serie"))

        shows = await self._tvmaze.search_shows(title)

        if not shows:
            not_found_msg = (
                f"🔎 I couldn't find <b>{html.escape(title)}</b>"
                + (f" ({year})" if year else "")
                + " on TVMaze.\n\nTry a different title or include the year, e.g. <code>Breaking Bad 2008</code>."
            )
            return ProcessResult(message=not_found_msg)

        capped = shows[:_MAX_OPTIONS]
        self._pending_serie_selection[chat_id] = _SerieSelectionState(options=capped)
        return ProcessResult(message=self._serie_selection_message(title, capped))

    async def _save_movie(self, *, chat_id: int, raw_input: str) -> ProcessResult:
        title, year = _parse_title_and_year(raw_input)
        logger.info(
            "Movie search [chat_id=%s, title=%r, year=%s]", chat_id, title, year
        )

        await self._telegram.send_message(chat_id, self._searching_message(title, "movie"))

        if self._omdb is None:
            await self._telegram.send_message(
                chat_id, self._progress_message("movie", title)
            )
            return await self._do_notion_save(
                chat_id=chat_id, item_type="movie", title=title, enrichment=None
            )

        omdb_movie = await self._omdb.search_movie(title, year)

        if omdb_movie is None:
            not_found_msg = (
                f"🔎 I couldn't find <b>{html.escape(title)}</b>"
                + (f" ({year})" if year else "")
                + " on OMDB.\n\nTry a different title or include the year, e.g. <code>Inception 2010</code>."
            )
            return ProcessResult(message=not_found_msg)

        enrichment = self._build_movie_enrichment(omdb_movie)
        display_title = omdb_movie.title
        await self._telegram.send_message(
            chat_id, self._progress_message("movie", display_title)
        )
        return await self._do_notion_save(
            chat_id=chat_id, item_type="movie", title=display_title, enrichment=enrichment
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
            romaji=media.romaji or None,
            english=media.english or None,
        )

    @staticmethod
    def _build_serie_enrichment(show: TvMazeShow) -> MediaEnrichment:
        return MediaEnrichment(
            cover_url=show.poster_url,
            description=show.summary,
            genres=show.genres or None,
            channel_name=show.channel_name,
            start_date=show.premiered,
            end_date=show.ended,
        )

    @staticmethod
    def _build_movie_enrichment(movie: OmdbMovie) -> MediaEnrichment:
        return MediaEnrichment(
            cover_url=movie.poster_url,
            description=movie.plot,
            genres=movie.genres or None,
            year=movie.year,
            director=movie.director,
            writer=movie.writer,
            actors=movie.actors,
        )

    @staticmethod
    def _titles_match(user_title: str, media: AniListMedia) -> bool:
        normalized = user_title.strip().lower()
        return (
            normalized == (media.romaji or "").lower()
            or normalized == (media.english or "").lower()
        )

    @staticmethod
    def _build_match_options(media: AniListMedia) -> list[str]:
        """Options shown when a Media result doesn't exactly match the searched romaji."""
        seen: set[str] = set()
        options: list[str] = []
        for candidate in [media.display_title, media.romaji] + (media.synonyms or []):
            key = candidate.strip().lower()
            if candidate.strip() and key not in seen:
                seen.add(key)
                options.append(candidate.strip())
            if len(options) >= _MAX_OPTIONS:
                break
        return options

    def _cancelled_message(self) -> ProcessResult:
        return ProcessResult(
            message=(
                f"❌ Cancelled. {html.escape(self._contact_name)}, "
                "send <code>/addanime</code>, <code>/addserie</code>, or <code>/addmovie</code> whenever you're ready."
            )
        )

    def _prompt_for_title(self, item_type: str) -> str:
        if item_type == "movie":
            return (
                f"😉 Got it! {html.escape(self._contact_name)}.\n\n"
                f"Send me the {self._icon(item_type)} movie title."
                " You can also include the year for a more precise match, e.g. <code>Inception</code> or <code>Inception 2010</code>."
            )
        return (
            f"😉 Got it! {html.escape(self._contact_name)}.\n\n"
            f"Now send me the {self._icon(item_type)} {html.escape(self._label(item_type))} title."
        )

    def _searching_message(self, title: str, item_type: str = "anime") -> str:
        if item_type == "movie":
            return f"🔍 Looking up <b>{html.escape(title)}</b> on OMDB..."
        if item_type == "serie":
            return f"🔍 Looking up <b>{html.escape(title)}</b> on TVMaze..."
        return f"🔍 Looking up <b>{html.escape(title)}</b> on AniList..."

    def _serie_selection_message(self, original: str, shows: list[TvMazeShow]) -> str:
        lines = [
            f"📺 Results for <b>{html.escape(original)}</b>:",
            "",
        ]
        for i, show in enumerate(shows, 1):
            channel = f" · <i>{html.escape(show.channel_name)}</i>" if show.channel_name else ""
            year = f" ({show.year})" if show.year else ""
            summary_preview = ""
            if show.summary:
                trimmed = show.summary[:100]
                if len(show.summary) > 100:
                    trimmed += "…"
                summary_preview = f"\n   <i>{html.escape(trimmed)}</i>"
            lines.append(f"{i}. <b>{html.escape(show.title)}</b>{year}{channel}{summary_preview}")
        lines.append("")
        lines.append("Reply with the number, or /cancel to abort.")
        return "\n".join(lines)

    def _selection_message(self, original: str, results: list[AniListResult]) -> str:
        lines = [
            f"🔍 Results for <b>{html.escape(original)}</b>:",
            "",
        ]
        for i, r in enumerate(results, 1):
            fmt = f" <i>({r.format})</i>" if r.format else ""
            lines.append(f"{i}. {html.escape(r.display_title)}{fmt}")
        lines.append("")
        lines.append("Reply with the number, or /cancel to abort.")
        return "\n".join(lines)

    def _confirmation_message(
        self, searched: str, media: AniListMedia, options: list[str]
    ) -> str:
        lines = [
            f"🔍 I searched for <b>{html.escape(searched)}</b> and found:",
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
                "I've just updated the missing information."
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
