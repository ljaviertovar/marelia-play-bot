from __future__ import annotations

import logging
from dataclasses import dataclass, field

import httpx

logger = logging.getLogger(__name__)

OMDB_BASE_URL = "https://www.omdbapi.com/"


@dataclass
class OmdbMovie:
    title: str
    year: int | None
    plot: str | None
    poster_url: str | None
    genres: list[str] = field(default_factory=list)
    director: str | None = None
    writer: str | None = None
    actors: str | None = None
    imdb_id: str | None = None


class OmdbClient:
    def __init__(self, api_key: str, timeout_seconds: float = 15.0) -> None:
        self._api_key = api_key
        self._client = httpx.AsyncClient(timeout=timeout_seconds)

    async def close(self) -> None:
        await self._client.aclose()

    async def search_movie(self, title: str, year: int | None = None) -> OmdbMovie | None:
        params: dict[str, str] = {
            "t": title,
            "plot": "full",
            "apikey": self._api_key,
        }
        if year is not None:
            params["y"] = str(year)

        logger.info("OMDB 🔎 searching [title=%r, year=%s]", title, year)

        try:
            response = await self._client.get(OMDB_BASE_URL, params=params)
            response.raise_for_status()
            data = response.json()
        except httpx.HTTPError as exc:
            logger.warning("OMDB ❌ request failed [title=%r, year=%s]: %s", title, year, exc)
            return None

        if data.get("Response") != "True":
            logger.info(
                "OMDB 🔍 not found [title=%r, year=%s] — %s",
                title,
                year,
                data.get("Error", "unknown error"),
            )
            return None

        def _clean(value: object) -> str | None:
            if not isinstance(value, str):
                return None
            stripped = value.strip()
            return None if stripped in {"N/A", ""} else stripped

        def _parse_year(value: object) -> int | None:
            raw = _clean(value)
            if not raw:
                return None
            try:
                return int(raw[:4])
            except ValueError:
                return None

        def _parse_genres(value: object) -> list[str]:
            raw = _clean(value)
            if not raw:
                return []
            return [g.strip() for g in raw.split(",") if g.strip()]

        movie = OmdbMovie(
            title=_clean(data.get("Title")) or title,
            year=_parse_year(data.get("Year")),
            plot=_clean(data.get("Plot")),
            poster_url=_clean(data.get("Poster")),
            genres=_parse_genres(data.get("Genre")),
            director=_clean(data.get("Director")),
            writer=_clean(data.get("Writer")),
            actors=_clean(data.get("Actors")),
            imdb_id=_clean(data.get("imdbID")),
        )
        _plot_preview = (movie.plot or "—")[:120] + ("…" if movie.plot and len(movie.plot) > 120 else "")
        logger.info("OMDB ✅ found   : %r (%s) — %s", movie.title, movie.year, movie.imdb_id or "—")
        logger.info("  genres       : %s", ", ".join(movie.genres) if movie.genres else "—")
        logger.info("  director     : %s", movie.director or "—")
        logger.info("  writer       : %s", movie.writer or "—")
        logger.info("  actors       : %s", movie.actors or "—")
        logger.info("  poster       : %s", movie.poster_url or "—")
        logger.info("  plot         : %s", _plot_preview)
        return movie
