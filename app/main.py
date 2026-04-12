from __future__ import annotations

import html
import logging

from fastapi import FastAPI, Request

from app.config import configure_logging, get_settings
from app.notion.client import NotionClient
from app.services.media_service import MediaService
from app.telegram.handler import (
    TelegramClient,
    TelegramUpdate,
    UpdateDeduplicator,
    log_incoming_command,
    parse_supported_command,
)

configure_logging()
logger = logging.getLogger(__name__)

try:
    from dotenv import load_dotenv
except ModuleNotFoundError:
    load_dotenv = None

if load_dotenv is not None:
    load_dotenv()

settings = get_settings()

app = FastAPI(title="Marelia Play Bot")

deduplicator = UpdateDeduplicator()
telegram_client = TelegramClient(settings.telegram_bot_token)
notion_client = None
if (
    settings.notion_api_key
    and (
        settings.notion_anime_database_id
        or settings.notion_serie_database_id
        or settings.notion_movie_database_id
    )
):
    notion_client = NotionClient(
        settings.notion_api_key,
        anime_database_id=settings.notion_anime_database_id,
        serie_database_id=settings.notion_serie_database_id,
        movie_database_id=settings.notion_movie_database_id,
        anime_template_id=settings.notion_anime_template_id,
        serie_template_id=settings.notion_serie_template_id,
        movie_template_id=settings.notion_movie_template_id,
    )
media_service = MediaService(
    notion_client=notion_client,
    telegram_client=telegram_client,
    dry_run=settings.dry_run,
    contact_name=settings.telegram_contact_name,
    omdb_api_key=settings.omdb_api_key,
)


def _hello_message() -> str:
    name = html.escape(settings.telegram_contact_name)
    return (
        f"Hi {name} 👋\n\n"
        "I'm here to help with your media lists.\n"
        "Start with <code>/addanime</code>, <code>/addserie</code>, or <code>/addmovie</code>, "
        "then send me the title and I'll prepare it for Notion."
    )


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.on_event("startup")
async def startup() -> None:
    try:
        await telegram_client.set_my_commands()
    except Exception as exc:
        logger.warning("No se pudieron registrar los slash commands de Telegram: %s", exc)


@app.post("/telegram/webhook")
async def telegram_webhook(request: Request) -> dict[str, bool]:
    payload = await request.json()
    update = TelegramUpdate.model_validate(payload)

    if deduplicator.is_duplicate(update.update_id):
        return {"ok": True}

    if not update.message:
        return {"ok": True}

    chat_id = update.message.chat.id
    if chat_id not in settings.allowed_chat_ids:
        logger.warning("Chat no autorizado [chat_id=%s]", chat_id)
        return {"ok": True}

    command = parse_supported_command(update.message)

    try:
        if command is None:
            text = (update.message.text or "").strip()
            if text and (
                media_service.is_waiting_for_selection(chat_id)
                or media_service.is_waiting_for_confirmation(chat_id)
            ):
                result = await media_service.process_confirmation(chat_id=chat_id, choice_text=text)
            elif text and media_service.is_waiting_for_title(chat_id):
                result = await media_service.process_pending_title(chat_id=chat_id, title=text)
            else:
                log_incoming_command(update, command)
                await telegram_client.send_message(chat_id, _hello_message())
                return {"ok": True}
        elif command.kind == "prompt_title" and command.item_type:
            log_incoming_command(update, command)
            result = await media_service.process_add_request(
                chat_id=chat_id,
                item_type=command.item_type,
                title=None,
            )
        elif command.kind == "add" and command.item_type:
            log_incoming_command(update, command)
            result = await media_service.process_add_request(
                chat_id=chat_id,
                item_type=command.item_type,
                title=command.title,
            )
        else:
            log_incoming_command(update, command)
            await telegram_client.send_message(chat_id, _hello_message())
            return {"ok": True}

        await telegram_client.send_message(chat_id, result.message)
        return {"ok": True}
    except Exception as exc:
        logger.exception("Error al procesar el mensaje: %s", exc)
        await telegram_client.send_message(
            chat_id,
            (
                f"⚠️ Sorry, {html.escape(settings.telegram_contact_name)}.\n\n"
                "Something went wrong on my side. Please try again in a moment."
            ),
        )
        return {"ok": True}


@app.on_event("shutdown")
async def shutdown() -> None:
    await telegram_client.close()
    if notion_client is not None:
        await notion_client.close()
