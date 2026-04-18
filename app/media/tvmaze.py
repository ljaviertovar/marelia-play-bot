from __future__ import annotations

import html
import logging
import re
from dataclasses import dataclass, field

import httpx

logger = logging.getLogger(__name__)

TVMAZE_SEARCH_URL = "https://api.tvmaze.com/search/shows"

_HTML_TAG_RE = re.compile(r"<[^>]+>")


def _strip_html(text: str) -> str:
    """Remove HTML tags and unescape HTML entities."""
    return html.unescape(_HTML_TAG_RE.sub("", text)).strip()


@dataclass
class TvMazeShow:
    title: str
    year: int | None
    summary: str | None
    poster_url: str | None
    genres: list[str] = field(default_factory=list)
    channel_name: str | None = None
    status: str | None = None
    imdb_id: str | None = None
    premiered: str | None = None
    ended: str | None = None


class TvMazeClient:
    def __init__(self, timeout_seconds: float = 15.0) -> None:
        self._client = httpx.AsyncClient(timeout=timeout_seconds)

    async def close(self) -> None:
        await self._client.aclose()

    async def search_shows(self, query: str) -> list[TvMazeShow]:
        logger.info("TVMaze 🔎 searching [query=%r]", query)

        try:
            response = await self._client.get(
                TVMAZE_SEARCH_URL,
                params={"q": query},
            )
            response.raise_for_status()
            results = response.json()
        except httpx.HTTPError as exc:
            logger.warning("TVMaze ❌ request failed [query=%r]: %s", query, exc)
            return []

        if not results:
            logger.info("TVMaze 🔍 no results for [query=%r]", query)
            return []

        shows = [self._parse_show(item.get("show") or {}) for item in results if item.get("show")]
        logger.info("TVMaze 📋 found %d results for [query=%r]", len(shows), query)
        return shows

    def _parse_show(self, show: dict) -> TvMazeShow:
        def _clean(value: object) -> str | None:
            if not isinstance(value, str):
                return None
            stripped = value.strip()
            return stripped if stripped else None

        def _parse_year(premiered: object) -> int | None:
            raw = _clean(premiered)
            if not raw or len(raw) < 4:
                return None
            try:
                return int(raw[:4])
            except ValueError:
                return None

        # Channel name: try network first, then webChannel
        channel_name: str | None = None
        network = show.get("network") or {}
        web_channel = show.get("webChannel") or {}
        channel_name = _clean(network.get("name")) or _clean(web_channel.get("name"))

        # Poster: prefer original, fall back to medium
        image = show.get("image") or {}
        poster_url = _clean(image.get("original")) or _clean(image.get("medium"))

        # Summary: strip HTML tags
        raw_summary = _clean(show.get("summary"))
        summary = _strip_html(raw_summary) if raw_summary else None

        # IMDB ID from externals
        externals = show.get("externals") or {}
        imdb_id = _clean(str(externals.get("imdb") or "")) or None

        genres = [g for g in (show.get("genres") or []) if isinstance(g, str) and g.strip()]

        title = _clean(show.get("name")) or "Unknown"
        show_obj = TvMazeShow(
            title=title,
            year=_parse_year(show.get("premiered")),
            summary=summary,
            poster_url=poster_url,
            genres=genres,
            channel_name=channel_name,
            status=_clean(show.get("status")),
            imdb_id=imdb_id,
            premiered=_clean(show.get("premiered")),
            ended=_clean(show.get("ended")),
        )

        logger.info(
            "TVMaze ✅ found   : %r (%s) — channel: %s",
            show_obj.title,
            show_obj.year,
            show_obj.channel_name or "—",
        )
        logger.info("  genres       : %s", ", ".join(show_obj.genres) if show_obj.genres else "—")
        logger.info("  status       : %s", show_obj.status or "—")
        logger.info("  poster       : %s", show_obj.poster_url or "—")

        return show_obj
