from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

import httpx

logger = logging.getLogger(__name__)

ANILIST_GRAPHQL_URL = "https://graphql.anilist.co"

_GRAPHQL_QUERY = """
query ($search: String, $type: MediaType) {
  Media(search: $search, type: $type) {
    title {
      romaji
      english
    }
    format
    siteUrl
    description
    coverImage {
      extraLarge
    }
    bannerImage
    genres
    synonyms
  }
}
"""

_GRAPHQL_LIST_QUERY = """
query ($search: String, $page: Int, $perPage: Int) {
  Page(page: $page, perPage: $perPage) {
    media(search: $search, type: ANIME, sort: SEARCH_MATCH) {
      id
      title {
        romaji
        english
      }
      format
      type
    }
  }
}
"""

_HTML_TAG_RE = re.compile(r"<[^>]+>")
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")


def _strip_html(text: str) -> str:
    cleaned = _HTML_TAG_RE.sub("", text)
    cleaned = _MULTI_NEWLINE_RE.sub("\n\n", cleaned)
    return cleaned.strip()


@dataclass
class AniListResult:
    """Lightweight result from the Page list query."""
    id: int
    romaji: str
    english: str | None
    format: str | None

    @property
    def display_title(self) -> str:
        return self.english or self.romaji


@dataclass
class AniListMedia:
    romaji: str
    english: str | None
    format: str | None
    site_url: str | None
    description: str | None
    cover_image_url: str | None
    banner_image_url: str | None
    genres: list[str] = field(default_factory=list)
    synonyms: list[str] = field(default_factory=list)

    @property
    def display_title(self) -> str:
        return self.english or self.romaji


class AniListClient:
    def __init__(self, timeout_seconds: float = 15.0) -> None:
        self._client = httpx.AsyncClient(
            timeout=timeout_seconds,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
        )

    async def close(self) -> None:
        await self._client.aclose()

    async def search_anime_list(self, title: str, per_page: int = 50) -> list[AniListResult]:
        """Return a ranked list of anime matching the search term."""
        try:
            response = await self._client.post(
                ANILIST_GRAPHQL_URL,
                json={
                    "query": _GRAPHQL_LIST_QUERY,
                    "variables": {"search": title, "page": 1, "perPage": per_page},
                },
            )
            response.raise_for_status()
            data = response.json()
        except httpx.HTTPError as exc:
            logger.warning("AniList list request failed: %s", exc)
            return []

        errors = data.get("errors")
        if errors:
            logger.warning("AniList list errors for %r: %s", title, errors)
            return []

        media_list = ((data.get("data") or {}).get("Page") or {}).get("media") or []
        results: list[AniListResult] = []
        for item in media_list:
            title_data = item.get("title") or {}
            romaji = (title_data.get("romaji") or "").strip()
            if not romaji:
                continue
            results.append(AniListResult(
                id=item.get("id") or 0,
                romaji=romaji,
                english=(title_data.get("english") or "").strip() or None,
                format=item.get("format") or None,
            ))
        logger.info(
            "AniList list for %r: %d results — %s",
            title,
            len(results),
            ", ".join(r.display_title for r in results[:5]),
        )
        return results

    async def search_anime(self, title: str) -> AniListMedia | None:
        try:
            response = await self._client.post(
                ANILIST_GRAPHQL_URL,
                json={
                    "query": _GRAPHQL_QUERY,
                    "variables": {"search": title, "type": "ANIME"},
                },
            )
            response.raise_for_status()
            data = response.json()
        except httpx.HTTPError as exc:
            logger.warning("AniList request failed: %s", exc)
            return None

        media_raw = (data.get("data") or {}).get("Media") or {}
        title_raw = media_raw.get("title") or {}
        cover_raw = (media_raw.get("coverImage") or {}).get("extraLarge")
        desc_preview = (_strip_html(media_raw.get("description") or ""))[:80]
        _table = "\n".join([
            f"  {'Field':<18} Value",
            f"  {'-'*18} {'-'*40}",
            f"  {'romaji':<18} {title_raw.get('romaji') or '-'}",
            f"  {'english':<18} {title_raw.get('english') or '-'}",
            f"  {'format':<18} {media_raw.get('format') or '-'}",
            f"  {'siteUrl':<18} {media_raw.get('siteUrl') or '-'}",
            f"  {'coverImage':<18} {cover_raw or '-'}",
            f"  {'bannerImage':<18} {media_raw.get('bannerImage') or '-'}",
            f"  {'genres':<18} {', '.join(media_raw.get('genres') or []) or '-'}",
            f"  {'synonyms':<18} {', '.join(media_raw.get('synonyms') or []) or '-'}",
            f"  {'description':<18} {desc_preview + '...' if desc_preview else '-'}",
        ])
        logger.info("AniList result for %r:\n%s", title, _table)

        errors = data.get("errors")
        if errors:
            logger.warning("AniList returned errors for %r: %s", title, errors)
            return None

        media = (data.get("data") or {}).get("Media")
        if not media:
            return None

        title_data = media.get("title") or {}
        cover = (media.get("coverImage") or {}).get("extraLarge")
        description_raw = media.get("description") or ""

        return AniListMedia(
            romaji=title_data.get("romaji") or "",
            english=title_data.get("english") or None,
            format=media.get("format") or None,
            site_url=media.get("siteUrl") or None,
            description=_strip_html(description_raw) if description_raw else None,
            cover_image_url=cover or None,
            banner_image_url=media.get("bannerImage") or None,
            genres=[g for g in (media.get("genres") or []) if g],
            synonyms=[s for s in (media.get("synonyms") or []) if s],
        )
