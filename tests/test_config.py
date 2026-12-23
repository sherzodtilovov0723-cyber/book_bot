import importlib

import config


def test_config_sanitizes_env_values(monkeypatch):
    monkeypatch.setenv("BOT_TOKEN", "  abc123token  ")
    monkeypatch.setenv("BOT_USERNAME", " @botname ")
    monkeypatch.setenv("CHANNEL_ID", "  -100123 ")
    monkeypatch.setenv("ADMIN_GROUP_ID", " not-an-int ")
    monkeypatch.setenv("DATABASE_URL", " sqlite+aiosqlite:///custom.db ")
    monkeypatch.setenv("ADMIN_IDS", " 101, 202, nope, 303 ")
    monkeypatch.setenv("LOCAL_ADMIN_PASSWORD", "  secret ")
    monkeypatch.setenv("LOCAL_ADMIN_HOST", " 0.0.0.0 ")
    monkeypatch.setenv("LOCAL_ADMIN_PORT", " 9876 ")
    monkeypatch.setenv("LOCAL_ADMIN_PUBLIC_URL", " https://admin.example.com/ ")
    monkeypatch.setenv("OPENAI_API_KEY", "  test-key ")
    monkeypatch.setenv("OPENAI_MODEL", "  test-model ")
    importlib.reload(config)

    assert config.config.BOT_TOKEN == "abc123token"
    assert config.config.BOT_USERNAME == "@botname"
    assert config.config.CHANNEL_ID == -100123
    assert config.config.ADMIN_GROUP_ID is None
    assert config.config.DATABASE_URL == "sqlite+aiosqlite:///custom.db"
    assert config.config.ADMIN_IDS == [101, 202, 303]
    assert config.config.LOCAL_ADMIN_PASSWORD == "secret"
    assert config.config.LOCAL_ADMIN_HOST == "0.0.0.0"
    assert config.config.LOCAL_ADMIN_PORT == 9876
    assert config.config.LOCAL_ADMIN_PUBLIC_URL == "https://admin.example.com/"
    assert config.config.OPENAI_API_KEY == "test-key"
    assert config.config.OPENAI_MODEL == "test-model"
    monkeypatch.setenv("BOT_TOKEN", "   ")
    monkeypatch.setenv("CHANNEL_ID", "   ")
    monkeypatch.setenv("ADMIN_IDS", "   ")
    importlib.reload(config)
    assert config.config.BOT_TOKEN == ""
    assert config.config.CHANNEL_ID == 0
    assert config.config.ADMIN_IDS == []
