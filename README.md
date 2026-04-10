# Marelia Play Bot

Bot de Telegram para registrar anime, series y peliculas en una base fija de Notion.

## Alcance
- Acepta estos comandos:
  - `/addanime <titulo>`
  - `/addserie <titulo>`
  - `/addmovie <titulo>`
- Si el comando llega sin titulo, el bot entra en modo espera y pide el nombre.
- Ignora chats no incluidos en `ALLOWED_CHAT_IDS`.
- Usa una sola base de datos de Notion y deja preparados template IDs por tipo para la siguiente iteracion.

## Stack
- Python 3.11+
- FastAPI
- httpx
- pydantic
- Telegram Bot API
- Notion API

## Instalacion
```bash
python3 -m venv venv
source venv/bin/activate
python -m pip install --upgrade pip
pip install -e .
pip install -e .[dev]
```

## Variables de entorno
- `TELEGRAM_BOT_TOKEN`
- `ALLOWED_CHAT_IDS`
- `TELEGRAM_CONTACT_NAME`
- `NOTION_API_KEY`
- `NOTION_ANIME_DATABASE_ID`
- `NOTION_SERIE_DATABASE_ID`
- `NOTION_MOVIE_DATABASE_ID`
- `NOTION_ANIME_TEMPLATE_ID`
- `NOTION_SERIE_TEMPLATE_ID`
- `NOTION_MOVIE_TEMPLATE_ID`
- `DRY_RUN`

## Ejecutar
```bash
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

## Webhook
```bash
curl -X POST "https://api.telegram.org/bot${TELEGRAM_BOT_TOKEN}/setWebhook" \
  -H "Content-Type: application/json" \
  -d '{"url":"https://TU_DOMINIO/telegram/webhook"}'
```

## Notas del scaffold
- El alta en Notion ya funciona con una pagina nueva en la base configurada.
- La deteccion de duplicados se hace por `tipo + titulo normalizado`.
- Los template IDs quedaron en `Settings` y en el cliente para que podamos conectar la logica exacta de templates despues, segun el esquema real de tu workspace.

## Tests
```bash
pytest -q
```
