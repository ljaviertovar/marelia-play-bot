from __future__ import annotations

import logging
from collections import deque
from dataclasses import dataclass

import httpx
from pydantic import BaseModel

logger = logging.getLogger(__name__)


class TelegramChat(BaseModel):
    id: int


class TelegramMessage(BaseModel):
    message_id: int
    chat: TelegramChat
    text: str | None = None


class TelegramUpdate(BaseModel):
    update_id: int
    message: TelegramMessage | None = None


@dataclass
class ParsedCommand:
    kind: str
    item_type: str | None = None
    title: str | None = None


class UpdateDeduplicator:
    def __init__(self, max_entries: int = 2000) -> None:
        self._seen = set()
        self._queue: deque[int] = deque()
        self._max_entries = max_entries

    def is_duplicate(self, update_id: int) -> bool:
        if update_id in self._seen:
            return True

        self._seen.add(update_id)
        self._queue.append(update_id)

        while len(self._queue) > self._max_entries:
            old = self._queue.popleft()
            self._seen.discard(old)

        return False


class TelegramClient:
    def __init__(self, bot_token: str, timeout_seconds: float = 20.0) -> None:
        self._bot_token = bot_token
        self._client = httpx.AsyncClient(timeout=timeout_seconds)

    async def close(self) -> None:
        await self._client.aclose()

    async def send_message(self, chat_id: int, text: str) -> None:
        url = f"https://api.telegram.org/bot{self._bot_token}/sendMessage"
        response = await self._client.post(
            url,
            json={
                "chat_id": chat_id,
                "text": text,
                "parse_mode": "HTML",
            },
        )
        response.raise_for_status()

    async def set_my_commands(self) -> None:
        url = f"https://api.telegram.org/bot{self._bot_token}/setMyCommands"
        response = await self._client.post(
            url,
            json={
                "commands": [
                    {"command": "addanime", "description": "Add anime to Notion"},
                    {"command": "addserie", "description": "Add series to Notion"},
                    {"command": "addmovie", "description": "Add movie to Notion"},
                ]
            },
        )
        response.raise_for_status()


def parse_supported_command(message: TelegramMessage) -> ParsedCommand | None:
    text = (message.text or "").strip()

    command_map = {
        "/addanime": "anime",
        "/addserie": "serie",
        "/addmovie": "movie",
    }

    for command_text, item_type in command_map.items():
        if text == command_text:
            return ParsedCommand(kind="prompt_title", item_type=item_type)

        prefix = f"{command_text} "
        if text.startswith(prefix) and len(text) > len(prefix):
            title = text[len(prefix) :].strip()
            if title:
                return ParsedCommand(kind="add", item_type=item_type, title=title)

    return None


def log_incoming_command(update: TelegramUpdate, command: ParsedCommand | None) -> None:
    chat_id = update.message.chat.id if update.message else None
    kind = command.kind if command else "unrecognized"
    logger.info("Message received - type: %s [chat_id=%s]", kind, chat_id)
