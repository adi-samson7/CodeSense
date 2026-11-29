"""Persisted, user-editable application settings (stored in SQLite ``application_settings``).

AI provider API keys are encrypted with Fernet and never returned to clients in clear text.
"""
from __future__ import annotations

import copy
from typing import Any

from app.core.config import get_settings
from app.core.secrets import decrypt, encrypt, mask
from app.database.session import SessionLocal
from app.models.entities import ApplicationSetting

PROVIDERS = ("ollama", "gemini", "openai", "anthropic")
CLOUD_PROVIDERS = {"gemini", "openai", "anthropic"}
PROVIDER_LABELS = {
    "ollama": "Ollama (local)",
    "gemini": "Google Gemini",
    "openai": "OpenAI-compatible",
    "anthropic": "Anthropic",
}


GEMINI_DEFAULT_MODEL = "gemini-3.8-flash"
RETIRED_GEMINI_MODELS = {"gemini-2.5-flash", "gemini-2.5-pro", "gemini-2.0-flash", "gemini-1.5-flash", "gemini-1.5-pro"}


def _defaults() -> dict[str, dict[str, Any]]:
    s = get_settings()
    return {
        "ai": {
            "active_provider": "ollama",
            "temperature": 0.2,
            "max_output_tokens": 2048,
            "providers": {
                "ollama": {"base_url": s.ollama_url, "model": s.chat_model, "num_ctx": 8192},
                "gemini": {"model": GEMINI_DEFAULT_MODEL, "api_key": None,
                           "base_url": "https://generativelanguage.googleapis.com/v1beta"},
                "openai": {"model": "gpt-4o-mini", "api_key": None, "base_url": "https://api.openai.com/v1"},
                "anthropic": {"model": "claude-sonnet-5-5", "api_key": None, "base_url": "https://api.anthropic.com"},
            },
            # explicit acknowledgement that retrieved snippets are sent to a third party
            "cloud_consent": {"gemini": False, "openai": False, "anthropic": False},
            # optional: use a different provider for heavy analysis (impact/docs/bug) than chat
            "analysis_provider": None,
        },
        "models": {
            "embedding_model": s.embedding_model,
            "reranker_model": s.reranker_model,
            "reranker_enabled": s.reranker_enabled,
        },
        "indexing": {
            "max_file_size_kb": s.max_file_size_kb,
            "chunk_max_lines": s.chunk_max_lines,
            "embedding_batch_size": s.embedding_batch_size,
            "respect_gitignore": True,
            "global_excludes": [],
        },
        "retrieval": {
            "top_k": s.retrieval_top_k,
            "candidates": s.retrieval_candidates,
            "graph_hops": 2,
            "rrf_k": 60,
        },
        "general": {"theme": "dark"},
    }


def _merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def get_section(name: str) -> dict[str, Any]:
    with SessionLocal() as db:
        row = db.get(ApplicationSetting, name)
        stored = row.value if row else {}
    merged = _merge(_defaults().get(name, {}), stored or {})
    if name == "ai":
        # Google retired these for new users; transparently move saved configs to the current default.
        g = merged.get("providers", {}).get("gemini")
        if g and g.get("model") in RETIRED_GEMINI_MODELS:
            g["model"] = GEMINI_DEFAULT_MODEL
    return merged


def put_section(name: str, value: dict[str, Any]) -> dict[str, Any]:
    with SessionLocal() as db:
        row = db.get(ApplicationSetting, name)
        merged = _merge(row.value if row else {}, value)
        if row is None:
            db.add(ApplicationSetting(key=name, value=merged))
        else:
            row.value = merged
        db.commit()
    return get_section(name)


# ---------------------------------------------------------------- AI provider helpers

def ai_settings_public() -> dict[str, Any]:
    """AI settings safe to return to the browser: keys masked, never decrypted."""
    ai = get_section("ai")
    out = copy.deepcopy(ai)
    for name, cfg in out["providers"].items():
        enc = cfg.pop("api_key", None)
        clear = decrypt(enc) if enc else None
        cfg["has_api_key"] = bool(clear)
        cfg["api_key_masked"] = mask(clear)
        cfg["label"] = PROVIDER_LABELS[name]
        cfg["is_cloud"] = name in CLOUD_PROVIDERS
    return out


def update_ai_settings(patch: dict[str, Any]) -> dict[str, Any]:
    """Apply a patch. ``providers.<name>.api_key``: str sets, "" clears, None/absent keeps."""
    current = get_section("ai")
    providers_patch = patch.pop("providers", {}) or {}
    for name, cfg in providers_patch.items():
        if name not in PROVIDERS:
            continue
        cfg = dict(cfg)
        if "api_key" in cfg:
            key = cfg.pop("api_key")
            if key == "":
                current["providers"][name]["api_key"] = None
            elif key:
                current["providers"][name]["api_key"] = encrypt(key.strip())
        for k in ("model", "base_url", "num_ctx"):
            if k in cfg and cfg[k] not in (None, ""):
                current["providers"][name][k] = cfg[k]
    for k in ("active_provider", "analysis_provider", "temperature", "max_output_tokens"):
        if k in patch:
            current[k] = patch[k]
    if "cloud_consent" in patch:
        current["cloud_consent"].update({k: bool(v) for k, v in patch["cloud_consent"].items() if k in CLOUD_PROVIDERS})
    with SessionLocal() as db:
        row = db.get(ApplicationSetting, "ai")
        if row is None:
            db.add(ApplicationSetting(key="ai", value=current))
        else:
            row.value = current
        db.commit()
    return ai_settings_public()


def provider_config(name: str) -> dict[str, Any]:
    """Full provider config with the decrypted key (server-side use only)."""
    ai = get_section("ai")
    cfg = dict(ai["providers"][name])
    enc = cfg.get("api_key")
    cfg["api_key"] = decrypt(enc) if enc else None
    cfg["cloud_consent"] = ai["cloud_consent"].get(name, False) if name in CLOUD_PROVIDERS else True
    cfg["temperature"] = ai.get("temperature", 0.2)
    cfg["max_output_tokens"] = ai.get("max_output_tokens", 2048)
    return cfg
