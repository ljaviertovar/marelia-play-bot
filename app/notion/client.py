from __future__ import annotations

import logging
from typing import Any

import httpx

from app.notion.utils import NotionMediaRecord, flatten_notion_pages

logger = logging.getLogger(__name__)

NOTION_VERSION = "2022-06-28"


def _title_prop(text: str) -> dict[str, Any]:
    return {"title": [{"text": {"content": text}}]}


def _select_prop(name: str) -> dict[str, Any]:
    return {"select": {"name": name}}


class NotionClient:
    def __init__(
        self,
        api_key: str,
        *,
        anime_database_id: str | None,
        serie_database_id: str | None,
        movie_database_id: str | None,
        anime_template_id: str | None,
        serie_template_id: str | None,
        movie_template_id: str | None,
        timeout_seconds: float = 20.0,
    ) -> None:
        self._database_ids = {
            "anime": anime_database_id,
            "serie": serie_database_id,
            "movie": movie_database_id,
        }
        self._template_ids = {
            "anime": anime_template_id,
            "serie": serie_template_id,
            "movie": movie_template_id,
        }
        self._client = httpx.AsyncClient(
            timeout=timeout_seconds,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Notion-Version": NOTION_VERSION,
                "Content-Type": "application/json",
            },
        )

    async def close(self) -> None:
        await self._client.aclose()

    async def search_by_title(self, title: str) -> list[NotionMediaRecord]:
        results: list[NotionMediaRecord] = []
        for database_id in self._database_ids.values():
            if not database_id:
                continue
            response = await self._client.post(
                f"https://api.notion.com/v1/databases/{database_id}/query",
                json={
                    "filter": {
                        "property": "Name",
                        "title": {"contains": title},
                    }
                },
            )
            response.raise_for_status()
            results.extend(flatten_notion_pages(response.json()))
        return results

    async def create_media_page(self, title: str, item_type: str) -> str:
        database_id = self._database_ids[item_type]
        if not database_id:
            raise ValueError(f"Notion database for media type {item_type!r} is not configured")
        template_id = self._template_ids.get(item_type)
        logger.debug(
            "Creating Notion page [type=%s, title=%r, database_id=%s, template_id=%s]",
            item_type,
            title,
            database_id,
            template_id,
        )
        response = await self._client.post(
            "https://api.notion.com/v1/pages",
            json={
                "parent": {"database_id": database_id},
                "properties": {
                    "Name": _title_prop(title),
                    "Media Type": _select_prop(item_type.capitalize()),
                },
                # Reserved for a later iteration once the real Notion schema is confirmed.
                "children": [],
            },
        )
        response.raise_for_status()
        return response.json()["id"]
