import pytest

from app.config import ConfigError, load_settings

ALL_VARS = ["BOT_TOKEN", "CHANNEL_ID", "GROUP_ID", "ADMIN_IDS", "ADMIN_CHAT_ID", "LLM_PROVIDER", "ANTHROPIC_API_KEY",
            "OPENAI_API_KEY", "GEMINI_API_KEY", "LLM_MODEL", "LLM_EFFORT", "MODERATION", "SOURCE_CHANNELS",
            "MAP_PROVIDER", "POLL_INTERVAL_SECONDS"]


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for v in ALL_VARS:
        monkeypatch.delenv(v, raising=False)


def test_missing_everything_lists_problems_in_uzbek():
    with pytest.raises(ConfigError) as e:
        load_settings(env_file=None)
    msg = str(e.value)
    assert "BOT_TOKEN berilmagan" in msg and "ANTHROPIC_API_KEY berilmagan" in msg and "GROUP_ID" in msg


def test_valid_gemini(monkeypatch):
    for k, v in {"BOT_TOKEN": "t", "CHANNEL_ID": "@k", "GROUP_ID": "-100", "ADMIN_IDS": "5, 6",
                 "LLM_PROVIDER": "gemini", "GEMINI_API_KEY": "x", "MODERATION": "false",
                 "SOURCE_CHANNELS": "@a, b"}.items():
        monkeypatch.setenv(k, v)
    s = load_settings(env_file=None)
    assert s.admin_ids == [5, 6] and s.admin_chat_id == 5
    assert s.llm_provider == "gemini" and s.llm_api_key == "x" and s.llm_model
    assert s.moderation is False and s.source_channels == ["a", "b"]


def test_try_post_mode_needs_only_llm(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    s = load_settings(need_telegram=False, env_file=None)
    assert s.llm_provider == "openai"


def test_bad_values(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "mistral")
    monkeypatch.setenv("ADMIN_IDS", "abc")
    monkeypatch.setenv("POLL_INTERVAL_SECONDS", "tez")
    with pytest.raises(ConfigError) as e:
        load_settings(need_telegram=False, env_file=None)
    msg = str(e.value)
    assert "LLM_PROVIDER noto'g'ri" in msg and "ADMIN_IDS" in msg and "POLL_INTERVAL_SECONDS" in msg


def test_moderation_cards_go_to_all_admins(monkeypatch):
    for k, v in {"BOT_TOKEN": "t", "CHANNEL_ID": "@k", "GROUP_ID": "-100", "ADMIN_IDS": "5, 6, 5",
                 "LLM_PROVIDER": "gemini", "GEMINI_API_KEY": "x"}.items():
        monkeypatch.setenv(k, v)
    s = load_settings(env_file=None)
    assert s.moderation_chat_ids == [5, 6]
