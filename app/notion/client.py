from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any

import httpx

from app.notion.utils import NotionMediaRecord, flatten_notion_pages

logger = logging.getLogger(__name__)

NOTION_VERSION = "2026-03-11"


def _title_prop(text: str) -> dict[str, Any]:
    return {"title": [{"text": {"content": text}}]}


def _select_prop(name: str) -> dict[str, Any]:
    return {"select": {"name": name}}


def _rich_text_prop(text: str) -> dict[str, Any]:
    return {"rich_text": [{"text": {"content": text}}]}


def _status_prop(name: str) -> dict[str, Any]:
    return {"status": {"name": name}}


def _number_prop(value: int | float) -> dict[str, Any]:
    return {"number": value}


def _multi_select_prop(names: list[str]) -> dict[str, Any]:
    return {"multi_select": [{"name": n} for n in names]}


def _url_prop(url: str) -> dict[str, Any]:
    return {"url": url}


def _date_prop(start: str, end: str | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {"start": start}
    if end:
        payload["end"] = end
    return {"date": payload}


@dataclass(frozen=True)
class MediaEnrichment:
    """Enrichment data from an external API (e.g. AniList / OMDB) to apply to a Notion page."""

    cover_url: str | None = None
    description: str | None = None
    genres: list[str] | None = None
    format_name: str | None = None
    site_url: str | None = None
    romaji: str | None = None
    english: str | None = None
    # Movie-specific fields
    year: int | None = None
    director: str | None = None
    writer: str | None = None
    actors: str | None = None
    # Serie-specific fields
    channel_name: str | None = None
    start_date: str | None = None
    end_date: str | None = None


def _paragraph_block(text: str) -> dict[str, Any]:
    return {
        "object": "block",
        "type": "paragraph",
        "paragraph": {
            "rich_text": [{"type": "text", "text": {"content": text}}],
        },
    }


def _bulleted_item_block(text: str) -> dict[str, Any]:
    return {
        "object": "block",
        "type": "bulleted_list_item",
        "bulleted_list_item": {
            "rich_text": [{"type": "text", "text": {"content": text}}],
        },
    }


def _extract_block_text(block: dict[str, Any]) -> str:
    block_type = block.get("type")
    if not block_type:
        return ""
    rich_text = ((block.get(block_type) or {}).get("rich_text") or [])
    return "".join(
        item.get("plain_text") or item.get("text", {}).get("content", "")
        for item in rich_text
    ).strip()


@dataclass(frozen=True)
class NotionPageResult:
    page_id: str
    page_url: str
    existed: bool
    template_applied: bool


class NotionAPIError(Exception):
    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


def _extract_notion_error_message(response: httpx.Response) -> str:
    try:
        payload = response.json()
    except ValueError:
        return response.text.strip() or f"HTTP {response.status_code}"

    message = payload.get("message")
    if isinstance(message, str) and message.strip():
        return message.strip()

    code = payload.get("code")
    if isinstance(code, str) and code.strip():
        return code.strip()

    return f"HTTP {response.status_code}"


def _raise_for_notion_status(response: httpx.Response) -> None:
    try:
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        detail = _extract_notion_error_message(response)
        raise NotionAPIError(detail, status_code=response.status_code) from exc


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
        self._data_source_ids: dict[str, str] = {}
        self._database_properties: dict[str, dict[str, dict[str, Any]]] = {}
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

    async def search_by_title(self, title: str, item_type: str) -> list[NotionMediaRecord]:
        data_source_id = await self._get_data_source_id(item_type)
        response = await self._request(
            "POST",
            f"https://api.notion.com/v1/data_sources/{data_source_id}/query",
            json={
                "page_size": 50,
                "filter": {
                    "property": "Name",
                    "title": {"contains": title},
                },
            },
        )
        results = flatten_notion_pages(response.json())
        return [page for page in results if page.page_id]

    async def save_media_page(
        self,
        title: str,
        item_type: str,
        *,
        enrichment: MediaEnrichment | None = None,
    ) -> NotionPageResult:
        matches = await self.search_by_title(title, item_type)
        existing = next((page for page in matches if self._matches_type(page, item_type)), None)
        if existing:
            await self._apply_template_to_page(existing.page_id, item_type)
            await self._wait_for_template(existing.page_id)
            await self._populate_page(
                existing.page_id, title, item_type,
                existing_page=existing, enrichment=enrichment,
            )
            return NotionPageResult(
                page_id=existing.page_id,
                page_url=existing.page_url,
                existed=True,
                template_applied=bool(self._template_ids.get(item_type)),
            )

        created = await self._create_blank_page(title, item_type)
        await self._apply_template_to_page(created.page_id, item_type)
        blocks = await self._wait_for_template(created.page_id)
        await self._populate_page(
            created.page_id, title, item_type,
            existing_page=None, enrichment=enrichment, template_blocks=blocks,
        )
        return created

    async def _create_blank_page(self, title: str, item_type: str) -> NotionPageResult:
        data_source_id = await self._get_data_source_id(item_type)
        response = await self._request(
            "POST",
            "https://api.notion.com/v1/pages",
            json={
                "parent": {"type": "data_source_id", "data_source_id": data_source_id},
                "properties": {"Name": _title_prop(title)},
            },
        )
        payload = response.json()
        return NotionPageResult(
            page_id=payload["id"],
            page_url=payload.get("url", ""),
            existed=False,
            template_applied=bool(self._template_ids.get(item_type)),
        )

    async def _apply_template_to_page(self, page_id: str, item_type: str) -> None:
        template_id = self._template_ids.get(item_type)
        if not template_id:
            return
        await self._request(
            "PATCH",
            f"https://api.notion.com/v1/pages/{page_id}",
            json={
                "template": {"type": "template_id", "template_id": template_id},
                "erase_content": True,
            },
        )

    async def _populate_page(
        self,
        page_id: str,
        title: str,
        item_type: str,
        *,
        existing_page: NotionMediaRecord | None,
        enrichment: MediaEnrichment | None = None,
        template_blocks: list[dict[str, Any]] | None = None,
    ) -> None:
        page_patch: dict[str, Any] = {}

        properties = await self._build_properties(
            item_type, title, existing_page=existing_page, enrichment=enrichment,
        )
        if properties:
            page_patch["properties"] = properties

        if enrichment and enrichment.cover_url:
            page_patch["cover"] = {
                "type": "external",
                "external": {"url": enrichment.cover_url},
            }

        if page_patch:
            await self._request(
                "PATCH",
                f"https://api.notion.com/v1/pages/{page_id}",
                json=page_patch,
            )

        blocks = template_blocks if template_blocks is not None else await self._list_block_children(page_id)

        if enrichment:
            await self._enrich_template_blocks(page_id, blocks, enrichment)
            if not blocks and item_type == "movie":
                movie_blocks = self._build_movie_body_blocks(enrichment)
                if movie_blocks:
                    await self._request(
                        "PATCH",
                        f"https://api.notion.com/v1/blocks/{page_id}/children",
                        json={"children": movie_blocks},
                    )
            elif not blocks and item_type == "serie":
                serie_blocks = self._build_serie_body_blocks(enrichment)
                if serie_blocks:
                    await self._request(
                        "PATCH",
                        f"https://api.notion.com/v1/blocks/{page_id}/children",
                        json={"children": serie_blocks},
                    )
        elif not self._has_generated_content(blocks, title):
            await self._request(
                "PATCH",
                f"https://api.notion.com/v1/blocks/{page_id}/children",
                json={"children": self._build_fallback_blocks(title, item_type)},
            )

    async def _build_properties(
        self,
        item_type: str,
        title: str,
        *,
        existing_page: NotionMediaRecord | None,
        enrichment: MediaEnrichment | None = None,
    ) -> dict[str, Any]:
        schema = await self._get_database_properties(item_type)
        properties: dict[str, Any] = {}
        raw_properties = existing_page.raw_properties if existing_page is not None else {}
        is_new_page = existing_page is None

        if "Name" in schema:
            properties["Name"] = _title_prop(title)

        if "Media Type" in schema:
            properties["Media Type"] = _select_prop(item_type.capitalize())

        if "Type" in schema:
            properties["Type"] = _select_prop(item_type.capitalize())

        if "Source" in schema:
            properties["Source"] = _rich_text_prop("Telegram")

        if "Status" in schema and (is_new_page or self._is_property_empty(raw_properties.get("Status"))):
            status_payload = self._build_default_property_payload(schema["Status"], "To Watch")
            if status_payload is not None:
                properties["Status"] = status_payload

        if "Score" in schema and (is_new_page or self._is_property_empty(raw_properties.get("Score"))):
            score_payload = self._build_default_property_payload(schema["Score"], "TBD")
            if score_payload is not None:
                properties["Score"] = score_payload

        if enrichment:
            if enrichment.genres:
                for genre_key in ("Genres", "Genre", "Gender"):
                    if genre_key in schema:
                        prop_type = schema[genre_key].get("type")
                        if prop_type == "multi_select" or prop_type == "select":
                            # Always use multi_select: genre fields are multi-valued by nature.
                            # Schema inference may report "select" even when the real type is
                            # "multi_select", so we trust the actual Notion property definition.
                            properties[genre_key] = _multi_select_prop(enrichment.genres)
                        break
            if enrichment.format_name:
                for fmt_key in ("Format", "format"):
                    if fmt_key in schema and schema[fmt_key].get("type") == "select":
                        properties[fmt_key] = _select_prop(
                            enrichment.format_name.replace("_", " ").title()
                        )
                        break
            if enrichment.cover_url:
                for cover_key in ("Cover", "cover", "Poster"):
                    if cover_key in schema:
                        prop_type = schema[cover_key].get("type")
                        if prop_type == "url":
                            properties[cover_key] = _url_prop(enrichment.cover_url)
                        elif prop_type == "files":
                            properties[cover_key] = {
                                "files": [{
                                    "type": "external",
                                    "name": "poster",
                                    "external": {"url": enrichment.cover_url},
                                }]
                            }
                        break
            if enrichment.site_url:
                for url_key in ("URL", "AniList URL", "AniList", "Link", "Site"):
                    if url_key in schema and schema[url_key].get("type") == "url":
                        properties[url_key] = _url_prop(enrichment.site_url)
                        break
            if enrichment.year is not None and "Year" in schema:
                if schema["Year"].get("type") == "number":
                    properties["Year"] = _number_prop(enrichment.year)
            if enrichment.start_date:
                for start_key in ("Start Date", "Premiered", "Start"):
                    if start_key in schema and schema[start_key].get("type") == "date":
                        properties[start_key] = _date_prop(enrichment.start_date)
                        break
            if enrichment.end_date:
                for end_key in ("End Date", "Ended", "End"):
                    if end_key in schema and schema[end_key].get("type") == "date":
                        properties[end_key] = _date_prop(enrichment.end_date)
                        break

        return properties

    async def _get_data_source_id(self, item_type: str) -> str:
        cached = self._data_source_ids.get(item_type)
        if cached:
            return cached

        database_id = self._database_ids.get(item_type)
        if not database_id:
            raise ValueError(f"Notion database for media type {item_type!r} is not configured")

        response = await self._request(
            "GET",
            f"https://api.notion.com/v1/databases/{database_id}",
        )
        payload = response.json()
        data_sources = payload.get("data_sources") or []
        if not data_sources:
            raise NotionAPIError(
                f"Database {database_id} does not expose a data source for {item_type}.",
            )

        data_source_id = str((data_sources[0] or {}).get("id") or "").strip()
        if not data_source_id:
            raise NotionAPIError(
                f"Could not resolve a valid data source id for {item_type}.",
            )

        self._data_source_ids[item_type] = data_source_id
        return data_source_id

    async def _get_database_properties(self, item_type: str) -> dict[str, dict[str, Any]]:
        cached = self._database_properties.get(item_type)
        if cached is not None:
            return cached

        database_id = self._database_ids.get(item_type)
        if not database_id:
            raise ValueError(f"Notion database for media type {item_type!r} is not configured")

        response = await self._request(
            "GET",
            f"https://api.notion.com/v1/databases/{database_id}",
        )
        payload = response.json()
        properties = payload.get("properties")
        if not isinstance(properties, dict) or not properties:
            # Notion API 2026-03-11 no longer returns properties in the DB response.
            # Fall back to inferring the schema from a sample data source query.
            properties = await self._infer_schema_from_data_source(item_type)
        self._database_properties[item_type] = properties
        return properties

    async def _infer_schema_from_data_source(self, item_type: str) -> dict[str, dict[str, Any]]:
        try:
            data_source_id = await self._get_data_source_id(item_type)
            response = await self._request(
                "POST",
                f"https://api.notion.com/v1/data_sources/{data_source_id}/query",
                json={"page_size": 1},
            )
            results = response.json().get("results") or []
            if results:
                page_props = results[0].get("properties") or {}
                return {
                    name: {"type": prop.get("type", ""), "id": prop.get("id", "")}
                    for name, prop in page_props.items()
                }
        except Exception:
            logger.warning("Could not infer database schema for %r from data source", item_type)
        return {}

    async def _wait_for_template(
        self,
        page_id: str,
        *,
        attempts: int = 8,
        delay_seconds: float = 1.0,
    ) -> list[dict[str, Any]]:
        last_blocks: list[dict[str, Any]] = []
        for attempt in range(1, attempts + 1):
            blocks = await self._list_block_children(page_id)
            last_blocks = blocks
            if blocks:
                logger.debug(
                    "Template/content detected on page [page_id=%s, attempt=%s, blocks=%s]",
                    page_id,
                    attempt,
                    len(blocks),
                )
                return blocks
            if attempt < attempts:
                await asyncio.sleep(delay_seconds)
        return last_blocks

    async def _list_block_children(self, block_id: str) -> list[dict[str, Any]]:
        response = await self._request(
            "GET",
            f"https://api.notion.com/v1/blocks/{block_id}/children?page_size=100",
        )
        payload = response.json()
        results = payload.get("results")
        return results if isinstance(results, list) else []

    def _build_fallback_blocks(self, title: str, item_type: str) -> list[dict[str, Any]]:
        label = item_type.capitalize()
        return [
            _paragraph_block(f"{label} entry prepared by Marelia Play Bot."),
            _bulleted_item_block(f"Title: {title}"),
            _bulleted_item_block(f"Type: {label}"),
            _bulleted_item_block("Source: Telegram"),
        ]

    def _build_serie_body_blocks(self, enrichment: MediaEnrichment) -> list[dict[str, Any]]:
        """Build body blocks for a new serie page when no template is applied."""
        blocks: list[dict[str, Any]] = []
        if enrichment.cover_url:
            blocks.append({
                "object": "block",
                "type": "image",
                "image": {"type": "external", "external": {"url": enrichment.cover_url}},
            })
        if enrichment.description:
            blocks.append(_paragraph_block(enrichment.description[:2000]))
        if enrichment.channel_name:
            blocks.append(_bulleted_item_block(f"Channel: {enrichment.channel_name}"))
        return blocks

    def _build_movie_body_blocks(self, enrichment: MediaEnrichment) -> list[dict[str, Any]]:
        """Build body blocks for a new movie page when no template is applied."""
        blocks: list[dict[str, Any]] = []
        if enrichment.cover_url:
            blocks.append({
                "object": "block",
                "type": "image",
                "image": {"type": "external", "external": {"url": enrichment.cover_url}},
            })
        if enrichment.description:
            blocks.append(_paragraph_block(enrichment.description[:2000]))
        if enrichment.director:
            blocks.append(_bulleted_item_block(f"Director: {enrichment.director}"))
        if enrichment.writer:
            blocks.append(_bulleted_item_block(f"Writer: {enrichment.writer}"))
        if enrichment.actors:
            blocks.append(_bulleted_item_block(f"Actors: {enrichment.actors}"))
        return blocks

    async def _enrich_template_blocks(
        self,
        page_id: str,
        blocks: list[dict[str, Any]],
        enrichment: MediaEnrichment,
    ) -> None:
        """Walk the template blocks and fill every known placeholder with enrichment data.
        Never inserts new top-level blocks — only updates existing ones.
        """
        logger.info(
            "Enriching template blocks [page_id=%s, block_count=%d]",
            page_id,
            len(blocks),
        )
        for block in blocks:
            block_type = block.get("type", "")
            block_id = block.get("id", "")
            if not block_id:
                continue

            block_text_raw = _extract_block_text(block)
            logger.info(
                "  Block [type=%s, id=%s, text=%r]",
                block_type,
                block_id,
                block_text_raw[:80],
            )

            # ── Image block → set cover URL ───────────────────────────────────
            if block_type == "image" and enrichment.cover_url:
                logger.info("    → updating image block")
                await self._update_image_block(block_id, enrichment.cover_url)
                continue

            # ── column_list → recurse into columns to find image blocks ───────
            if block_type == "column_list":
                columns = await self._list_block_children(block_id)
                for column in columns:
                    col_id = column.get("id", "")
                    if not col_id:
                        continue
                    col_children = await self._list_block_children(col_id)
                    for col_block in col_children:
                        cb_type = col_block.get("type", "")
                        cb_id = col_block.get("id", "")
                        if cb_type == "image" and enrichment.cover_url and cb_id:
                            logger.info("    → updating image block inside column_list")
                            await self._update_image_block(cb_id, enrichment.cover_url)
                continue

            # ── Toggle / Callout → look for Description/Plot/Summary section ──
            if block_type in {"toggle", "callout"} and enrichment.description:
                block_text = block_text_raw.lower()
                is_plot_section = (
                    "description" in block_text
                    or "plot" in block_text
                    or "synopsis" in block_text
                    or "summary" in block_text
                )
                logger.info(
                    "    → toggle/callout, is plot section: %s",
                    is_plot_section,
                )
                if is_plot_section:
                    children = await self._list_block_children(block_id)
                    logger.info("      children count: %d", len(children))
                    if children:
                        await self._fill_first_empty_paragraph(block_id, children, enrichment.description)
                    else:
                        # Callout is empty — append description as a new child paragraph
                        await self._request(
                            "PATCH",
                            f"https://api.notion.com/v1/blocks/{block_id}/children",
                            json={"children": [_paragraph_block(enrichment.description[:2000])]},
                        )
                        logger.info("      → appended plot paragraph to empty callout")
                continue


            # ── Bullet items → fill Notes placeholders ────────────────────────
            if block_type == "bulleted_list_item":
                filled = self._resolve_notes_placeholder(block_text_raw, enrichment)
                if filled is not None:
                    await self._update_block_text(block_id, block_type, filled)

    async def _fill_first_empty_paragraph(
        self,
        parent_id: str,
        children: list[dict[str, Any]],
        text: str,
    ) -> None:
        """Update the first empty paragraph block inside a parent (e.g. toggle children)."""
        _TEXT_TYPES = {"paragraph", "bulleted_list_item", "numbered_list_item"}
        for child in children:
            child_type = child.get("type", "")
            child_id = child.get("id", "")
            if not child_id or child_type not in _TEXT_TYPES:
                continue
            rich_text = (child.get(child_type) or {}).get("rich_text") or []
            existing = "".join(
                (item.get("plain_text") or item.get("text", {}).get("content", "")).strip()
                for item in rich_text
            )
            if not existing:
                await self._update_block_text(child_id, child_type, text[:2000])
                return

    async def _update_image_block(self, block_id: str, url: str) -> None:
        await self._request(
            "PATCH",
            f"https://api.notion.com/v1/blocks/{block_id}",
            json={
                "image": {
                    "external": {"url": url},
                }
            },
        )

    async def _update_block_text(
        self, block_id: str, block_type: str, text: str
    ) -> None:
        await self._request(
            "PATCH",
            f"https://api.notion.com/v1/blocks/{block_id}",
            json={
                block_type: {
                    "rich_text": [{"type": "text", "text": {"content": text}}],
                }
            },
        )

    @staticmethod
    def _resolve_notes_placeholder(
        block_text: str,
        enrichment: MediaEnrichment,
    ) -> str | None:
        """Return the filled text for a Notes bullet placeholder, or None if not a match."""
        lower = block_text.strip().lower()
        # Match "Romaji:" or "Romaji: " (empty value after colon)
        if lower.startswith("romaji"):
            value = enrichment.romaji or ""
            return f"Romaji: {value}"
        # Match "Name (EN):" / "Name(EN):" / "Name (EN)" variants
        if lower.startswith("name") and "en" in lower:
            value = enrichment.english or enrichment.romaji or ""
            return f"Name (EN): {value}"
        # Match "Format:"
        if lower.startswith("format"):
            value = (enrichment.format_name or "").replace("_", " ").title()
            return f"Format: {value}"
        # Movie placeholders
        if lower.startswith("director"):
            value = enrichment.director or ""
            return f"Director: {value}"
        if lower.startswith("writer"):
            value = enrichment.writer or ""
            return f"Writer: {value}"
        if lower.startswith("actors") or lower.startswith("cast"):
            value = enrichment.actors or ""
            return f"Actors: {value}"
        if lower.startswith("plot") or lower.startswith("synopsis"):
            value = (enrichment.description or "")[:2000]
            return f"Plot: {value}" if lower.startswith("plot") else f"Synopsis: {value}"
        if lower.startswith("summary"):
            value = (enrichment.description or "")[:2000]
            return f"Summary: {value}"
        if lower.startswith("channel"):
            value = enrichment.channel_name or ""
            return f"Channel: {value}"
        return None

    async def _fill_body_blocks(
        self, page_id: str, blocks: list[dict[str, Any]], description: str
    ) -> None:
        """Legacy fallback: update the first empty top-level paragraph."""
        _TEXT_BLOCK_TYPES = {"paragraph", "bulleted_list_item", "numbered_list_item"}
        for block in blocks:
            block_type = block.get("type")
            if block_type not in _TEXT_BLOCK_TYPES:
                continue
            block_id = block.get("id")
            if not block_id:
                continue
            rich_text = (block.get(block_type) or {}).get("rich_text") or []
            existing_text = "".join(
                (item.get("plain_text") or item.get("text", {}).get("content", "")).strip()
                for item in rich_text
            )
            if not existing_text:
                await self._update_block_text(block_id, block_type, description[:2000])
                return

    def _has_generated_content(self, blocks: list[dict[str, Any]], title: str) -> bool:
        expected = {
            f"Title: {title}".strip().lower(),
            "Source: Telegram".lower(),
        }
        for block in blocks:
            text = _extract_block_text(block).lower()
            if text in expected:
                return True
        return False

    def _matches_type(self, page: NotionMediaRecord, item_type: str) -> bool:
        if not page.media_type:
            return True
        return page.media_type.strip().lower() == item_type.lower()

    def _build_default_property_payload(
        self,
        schema_property: dict[str, Any],
        default_text: str,
    ) -> dict[str, Any] | None:
        property_type = schema_property.get("type")
        if property_type == "status":
            return _status_prop(default_text)
        if property_type == "select":
            return _select_prop(default_text)
        if property_type == "rich_text":
            return _rich_text_prop(default_text)
        if property_type == "number":
            try:
                return _number_prop(float(default_text))
            except ValueError:
                return None
        return None

    def _is_property_empty(self, prop: dict[str, Any] | None) -> bool:
        if not prop or not isinstance(prop, dict):
            return True

        property_type = prop.get("type")
        if property_type == "status":
            return not ((prop.get("status") or {}).get("name") or "").strip()
        if property_type == "select":
            return not ((prop.get("select") or {}).get("name") or "").strip()
        if property_type == "rich_text":
            return not any(
                (item.get("plain_text") or item.get("text", {}).get("content", "")).strip()
                for item in (prop.get("rich_text") or [])
            )
        if property_type == "number":
            return prop.get("number") is None
        if property_type == "title":
            return not any(
                (item.get("plain_text") or item.get("text", {}).get("content", "")).strip()
                for item in (prop.get("title") or [])
            )
        return False

    async def _request(
        self,
        method: str,
        url: str,
        *,
        json: dict[str, Any] | None = None,
        max_attempts: int = 4,
    ) -> httpx.Response:
        delay = 1.0
        last_error: Exception | None = None

        for attempt in range(1, max_attempts + 1):
            try:
                response = await self._client.request(method, url, json=json)
                if response.status_code in {429, 500, 502, 503, 504}:
                    retry_after = float(response.headers.get("Retry-After", delay))
                    logger.warning(
                        "Notion responded %s for %s %s, retrying in %ss (attempt %s/%s)",
                        response.status_code,
                        method,
                        url,
                        retry_after,
                        attempt,
                        max_attempts,
                    )
                    await asyncio.sleep(retry_after)
                    delay = max(delay * 2, retry_after)
                    continue

                _raise_for_notion_status(response)
                return response
            except NotionAPIError:
                raise
            except (httpx.TimeoutException, httpx.TransportError, httpx.HTTPStatusError) as exc:
                last_error = exc
                if attempt == max_attempts:
                    break
                await asyncio.sleep(delay)
                delay *= 2

        raise NotionAPIError(f"Notion request failed after retries: {last_error}")
