from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class NotionMediaRecord:
    page_id: str
    title: str
    media_type: str
    page_url: str
    raw_properties: dict[str, Any]


def flatten_notion_pages(payload: dict[str, Any]) -> list[NotionMediaRecord]:
    results = payload.get("results", [])
    records: list[NotionMediaRecord] = []

    for page in results:
        properties = page.get("properties", {})
        title_items = properties.get("Name", {}).get("title", [])
        title = "".join(
            item.get("plain_text", "") for item in title_items if item.get("type") == "text"
        ).strip()
        media_type = (
            properties.get("Media Type", {})
            .get("select", {})
            .get("name", "")
            .strip()
        )
        if title:
            records.append(
                NotionMediaRecord(
                    page_id=page.get("id", ""),
                    title=title,
                    media_type=media_type,
                    page_url=page.get("url", ""),
                    raw_properties=properties,
                )
            )

    return records
