"""API-key setup: what each task-brain choice writes to .env."""

from hallflame.overlay.setup import PROVIDERS, settings_for


def test_gemini_brain_keeps_auto(monkeypatch):
    assert settings_for("auto") == {"HALLFLAME_PLANNER": "auto"}


def test_provider_key_and_model(monkeypatch):
    out = settings_for("groq", " gsk_abc ", "llama-x")
    assert out == {"HALLFLAME_PLANNER": "groq", "GROQ_API_KEY": "gsk_abc", "HALLFLAME_GROQ_MODEL": "llama-x"}


def test_blank_key_keeps_saved_one():
    assert "ANTHROPIC_API_KEY" not in settings_for("claude", "  ")


def test_openai_clears_custom_address_and_custom_sets_it():
    assert settings_for("openai", "sk-1")["HALLFLAME_OPENAI_BASE_URL"] == ""
    out = settings_for("custom", "k", "my-model", "https://api.example.com/v1")
    assert out["HALLFLAME_PLANNER"] == "openai"
    assert out["HALLFLAME_OPENAI_BASE_URL"] == "https://api.example.com/v1"
    assert out["HALLFLAME_OPENAI_MODEL"] == "my-model"


def test_ollama_needs_no_key(monkeypatch):
    monkeypatch.setenv("HALLFLAME_PLANNER", "auto")
    out = settings_for("ollama")
    assert out["HALLFLAME_PLANNER"] == "ollama" and out["HALLFLAME_OPENAI_MODEL"] == "qwen3-vl"
    assert not any(k.endswith("_API_KEY") for k in out)


def test_every_provider_maps_to_a_planner_setting():
    from hallflame.config import Settings  # noqa: F401  (planner ids must be accepted by config)

    allowed = {"auto", "groq", "nvidia", "openrouter", "gemini", "claude", "openai", "ollama"}
    assert {settings_for(p.id)["HALLFLAME_PLANNER"] for p in PROVIDERS} <= allowed
