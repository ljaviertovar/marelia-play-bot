from __future__ import annotations

import re
import unicodedata

from app.notion.utils import NotionMediaRecord

_SEPARATORS_RE = re.compile(r"[\W_]+", re.UNICODE)


def normalize_media_text(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value)
    ascii_text = normalized.encode("ascii", "ignore").decode("ascii")
    collapsed = _SEPARATORS_RE.sub(" ", ascii_text.lower()).strip()
    return re.sub(r"\s+", " ", collapsed)


def make_media_key(item_type: str, title: str) -> str:
    return f"{normalize_media_text(item_type)}|{normalize_media_text(title)}"


def find_matching_page(
    candidates: list[NotionMediaRecord],
    item_type: str,
    title: str,
) -> NotionMediaRecord | None:
    expected = make_media_key(item_type, title)
    for candidate in candidates:
        if make_media_key(candidate.media_type, candidate.title) == expected:
            return candidate
    return None
