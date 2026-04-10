from app.config import get_settings


def test_get_settings_reads_environment(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "telegram-token")
    monkeypatch.setenv("TELEGRAM_CONTACT_NAME", "Marelia")
    monkeypatch.setenv("NOTION_API_KEY", "notion-key")
    monkeypatch.setenv("NOTION_DATABASE_ID", "cf61817bf7424e09b0cfb48122716977")
    monkeypatch.setenv("NOTION_ANIME_TEMPLATE_ID", "b720c6b05ff64f26bab6bdb4e8fe8740")
    monkeypatch.setenv("NOTION_SERIE_TEMPLATE_ID", "25d1965bc6434316a1c962e82c73be5a")
    monkeypatch.setenv("NOTION_MOVIE_TEMPLATE_ID", "7f9f7c8b5cd8497599442e97bf7616d2")
    monkeypatch.setenv("ALLOWED_CHAT_IDS", "123,456")
    monkeypatch.setenv("DRY_RUN", "true")

    settings = get_settings()

    assert settings.telegram_bot_token == "telegram-token"
    assert settings.telegram_contact_name == "Marelia"
    assert settings.notion_api_key == "notion-key"
    assert settings.notion_database_id == "cf61817b-f742-4e09-b0cf-b48122716977"
    assert settings.notion_anime_template_id == "b720c6b0-5ff6-4f26-bab6-bdb4e8fe8740"
    assert settings.notion_serie_template_id == "25d1965b-c643-4316-a1c9-62e82c73be5a"
    assert settings.notion_movie_template_id == "7f9f7c8b-5cd8-4975-9944-2e97bf7616d2"
    assert settings.allowed_chat_ids == {123, 456}
    assert settings.dry_run is True


def test_get_settings_normalizes_notion_ids(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "telegram-token")
    monkeypatch.setenv("TELEGRAM_CONTACT_NAME", "Marelia")
    monkeypatch.setenv("NOTION_API_KEY", "notion-key")
    monkeypatch.setenv("NOTION_DATABASE_ID", "https://www.notion.so/workspace/cf61817bf7424e09b0cfb48122716977")
    monkeypatch.setenv("NOTION_ANIME_TEMPLATE_ID", "Anime-b720c6b05ff64f26bab6bdb4e8fe8740")
    monkeypatch.setenv("NOTION_SERIE_TEMPLATE_ID", "Serie-25d1965bc6434316a1c962e82c73be5a")
    monkeypatch.setenv("NOTION_MOVIE_TEMPLATE_ID", "Movie-7f9f7c8b5cd8497599442e97bf7616d2")
    monkeypatch.setenv("ALLOWED_CHAT_IDS", "123")

    settings = get_settings()

    assert settings.notion_database_id == "cf61817b-f742-4e09-b0cf-b48122716977"
    assert settings.notion_anime_template_id == "b720c6b0-5ff6-4f26-bab6-bdb4e8fe8740"
    assert settings.notion_serie_template_id == "25d1965b-c643-4316-a1c9-62e82c73be5a"
    assert settings.notion_movie_template_id == "7f9f7c8b-5cd8-4975-9944-2e97bf7616d2"


def test_get_settings_rejects_empty_allowed_chat_ids(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "telegram-token")
    monkeypatch.setenv("TELEGRAM_CONTACT_NAME", "Marelia")
    monkeypatch.setenv("NOTION_API_KEY", "notion-key")
    monkeypatch.setenv("NOTION_DATABASE_ID", "cf61817bf7424e09b0cfb48122716977")
    monkeypatch.setenv("NOTION_ANIME_TEMPLATE_ID", "b720c6b05ff64f26bab6bdb4e8fe8740")
    monkeypatch.setenv("NOTION_SERIE_TEMPLATE_ID", "25d1965bc6434316a1c962e82c73be5a")
    monkeypatch.setenv("NOTION_MOVIE_TEMPLATE_ID", "7f9f7c8b5cd8497599442e97bf7616d2")
    monkeypatch.setenv("ALLOWED_CHAT_IDS", "   ")

    try:
        get_settings()
    except RuntimeError as exc:
        assert "ALLOWED_CHAT_IDS" in str(exc)
    else:
        raise AssertionError("Expected get_settings() to reject empty ALLOWED_CHAT_IDS")
