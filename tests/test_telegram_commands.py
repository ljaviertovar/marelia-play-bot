import asyncio

from app.telegram.handler import TelegramClient, TelegramMessage, parse_supported_command


def test_parse_addanime_without_title_returns_prompt_command():
    message = TelegramMessage(message_id=1, chat={"id": 123}, text="/addanime")

    command = parse_supported_command(message)

    assert command is not None
    assert command.kind == "prompt_title"
    assert command.item_type == "anime"
    assert command.title is None


def test_parse_addserie_without_title_returns_prompt_command():
    message = TelegramMessage(message_id=1, chat={"id": 123}, text="/addserie")

    command = parse_supported_command(message)

    assert command is not None
    assert command.kind == "prompt_title"
    assert command.item_type == "serie"


def test_parse_addmovie_without_title_returns_prompt_command():
    message = TelegramMessage(message_id=1, chat={"id": 123}, text="/addmovie")

    command = parse_supported_command(message)

    assert command is not None
    assert command.kind == "prompt_title"
    assert command.item_type == "movie"


def test_parse_old_formats_are_rejected():
    text_message = TelegramMessage(message_id=1, chat={"id": 123}, text="addmovie Dune")
    slash_text_message = TelegramMessage(message_id=1, chat={"id": 123}, text="/addmovie Dune")

    assert parse_supported_command(text_message) is None
    assert parse_supported_command(slash_text_message) is None


class _FakeResponse:
    def raise_for_status(self) -> None:
        return None


class _FakeHttpClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    async def post(self, url: str, json: dict) -> _FakeResponse:
        self.calls.append((url, json))
        return _FakeResponse()


def test_set_my_commands_registers_expected_commands():
    client = TelegramClient("token")
    fake_client = _FakeHttpClient()
    client._client = fake_client  # type: ignore[assignment]

    asyncio.run(client.set_my_commands())

    assert len(fake_client.calls) == 1
    _, payload = fake_client.calls[0]
    assert payload["commands"] == [
        {"command": "addanime", "description": "Add anime to Notion"},
        {"command": "addserie", "description": "Add series to Notion"},
        {"command": "addmovie", "description": "Add movie to Notion"},
    ]
