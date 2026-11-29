"""LLM providers. Ollama is the default (local). Gemini, OpenAI-compatible and Anthropic are
optional and only used when the user adds an API key AND explicitly consents to sending
retrieved code context to that provider."""
from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx

from app.core.app_settings import CLOUD_PROVIDERS, PROVIDERS, get_section, provider_config
from app.core.config import get_settings
from app.core.errors import AppError, ServiceUnavailable

log = logging.getLogger(__name__)


class LLMError(AppError):
    status_code = 502
    code = "llm_error"


@dataclass
class Message:
    role: str  # user | assistant
    content: str


class BaseProvider:
    name = "base"

    def __init__(self, cfg: dict[str, Any]):
        self.cfg = cfg
        self.model = cfg.get("model")
        self.timeout = httpx.Timeout(get_settings().llm_timeout_seconds, connect=60.0)

    @property
    def label(self) -> str:
        return f"{self.name}:{self.model}"

    async def stream(self, system: str, messages: list[Message], *, temperature: float | None = None,
                     max_tokens: int | None = None) -> AsyncIterator[str]:  # pragma: no cover - interface
        raise NotImplementedError
        yield ""

    async def complete(self, system: str, messages: list[Message], **kw) -> str:
        parts = []
        async for piece in self.stream(system, messages, **kw):
            parts.append(piece)
        return "".join(parts)

    async def list_models(self) -> list[str]:  # pragma: no cover - interface
        return []

    async def health(self) -> dict[str, Any]:
        models = await self.list_models()
        return {"status": "ok", "model": self.model, "model_available": (self.model in models) if models else None,
                "models": models[:100]}

    def _temp(self, t: float | None) -> float:
        return float(self.cfg.get("temperature", 0.2) if t is None else t)

    def _max(self, m: int | None) -> int:
        return int(m or self.cfg.get("max_output_tokens") or 2048)

    @staticmethod
    def _raise_for(resp: httpx.Response, provider: str) -> None:
        if resp.status_code < 400:
            return
        try:
            body = resp.json()
            msg = body.get("error", {}).get("message") if isinstance(body.get("error"), dict) else body.get("error")
            msg = msg or body.get("message") or json.dumps(body)[:300]
        except Exception:
            msg = resp.text[:300]
        if resp.status_code in (401, 403):
            raise LLMError(f"{provider}: authentication failed — check the API key ({msg})", status_code=401)
        if resp.status_code == 404:
            raise LLMError(f"{provider}: model or endpoint not found ({msg})", status_code=404)
        if resp.status_code == 429:
            raise LLMError(f"{provider}: rate limited or quota exceeded ({msg})", status_code=429)
        raise LLMError(f"{provider} error {resp.status_code}: {msg}")


class OllamaProvider(BaseProvider):
    name = "ollama"

    @property
    def base(self) -> str:
        return (self.cfg.get("base_url") or get_settings().ollama_url).rstrip("/")

    async def stream(self, system, messages, *, temperature=None, max_tokens=None):
        payload = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}] + [{"role": m.role, "content": m.content} for m in messages],
            "stream": True,
            "options": {"temperature": self._temp(temperature), "num_ctx": int(self.cfg.get("num_ctx") or 8192),
                        "num_predict": self._max(max_tokens)},
        }
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                async with client.stream("POST", f"{self.base}/api/chat", json=payload) as resp:
                    if resp.status_code >= 400:
                        await resp.aread()
                        self._raise_for(resp, "Ollama")
                    async for line in resp.aiter_lines():
                        if not line.strip():
                            continue
                        data = json.loads(line)
                        if data.get("error"):
                            raise LLMError(f"Ollama: {data['error']}")
                        piece = (data.get("message") or {}).get("content")
                        if piece:
                            yield piece
                        if data.get("done"):
                            break
        except httpx.ConnectError:
            raise ServiceUnavailable(f"Ollama is not reachable at {self.base}. Start it with `ollama serve`.")
        except httpx.ReadTimeout:
            raise LLMError("Ollama timed out while generating a response", status_code=504)

    async def list_models(self) -> list[str]:
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(5.0)) as client:
                resp = await client.get(f"{self.base}/api/tags")
                self._raise_for(resp, "Ollama")
                return sorted(m["name"] for m in resp.json().get("models", []))
        except httpx.ConnectError:
            raise ServiceUnavailable(f"Ollama is not reachable at {self.base}")


class GeminiProvider(BaseProvider):
    name = "gemini"

    @property
    def base(self) -> str:
        return (self.cfg.get("base_url") or "https://generativelanguage.googleapis.com/v1beta").rstrip("/")

    def _headers(self) -> dict[str, str]:
        return {"x-goog-api-key": self.cfg["api_key"], "content-type": "application/json"}

    async def stream(self, system, messages, *, temperature=None, max_tokens=None):
        payload = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "model" if m.role == "assistant" else "user", "parts": [{"text": m.content}]} for m in messages],
            "generationConfig": {"temperature": self._temp(temperature), "maxOutputTokens": self._max(max_tokens)},
        }
        model = self.model if self.model.startswith("models/") else f"models/{self.model}"
        url = f"{self.base}/{model}:streamGenerateContent?alt=sse"
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            async with client.stream("POST", url, json=payload, headers=self._headers()) as resp:
                if resp.status_code >= 400:
                    await resp.aread()
                    self._raise_for(resp, "Gemini")
                async for line in resp.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = json.loads(line[5:].strip() or "{}")
                    for cand in data.get("candidates", []) or []:
                        for part in (cand.get("content") or {}).get("parts", []) or []:
                            if part.get("text") and not part.get("thought"):
                                yield part["text"]
                    fb = data.get("promptFeedback", {})
                    if fb.get("blockReason"):
                        raise LLMError(f"Gemini blocked the prompt: {fb['blockReason']}")

    async def list_models(self) -> list[str]:
        async with httpx.AsyncClient(timeout=httpx.Timeout(10.0)) as client:
            resp = await client.get(f"{self.base}/models?pageSize=200", headers=self._headers())
            self._raise_for(resp, "Gemini")
            # chat-capable text models only (drop embedding / image / audio / video / live variants)
            skip = ("embedding", "image", "imagen", "veo", "tts", "aqa", "audio", "live", "robotics")
            names = (m["name"].removeprefix("models/") for m in resp.json().get("models", [])
                     if "generateContent" in (m.get("supportedGenerationMethods") or []))
            return sorted((n for n in names if not any(s in n.lower() for s in skip)), reverse=True)


class OpenAICompatibleProvider(BaseProvider):
    """OpenAI or any compatible API (Groq, OpenRouter, Together, Mistral, LM Studio, vLLM…)."""

    name = "openai"

    @property
    def base(self) -> str:
        return (self.cfg.get("base_url") or "https://api.openai.com/v1").rstrip("/")

    def _headers(self) -> dict[str, str]:
        h = {"content-type": "application/json"}
        if self.cfg.get("api_key"):
            h["authorization"] = f"Bearer {self.cfg['api_key']}"
        return h

    async def stream(self, system, messages, *, temperature=None, max_tokens=None):
        payload = {
            "model": self.model, "stream": True, "temperature": self._temp(temperature),
            "max_tokens": self._max(max_tokens),
            "messages": [{"role": "system", "content": system}] + [{"role": m.role, "content": m.content} for m in messages],
        }
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            async with client.stream("POST", f"{self.base}/chat/completions", json=payload, headers=self._headers()) as resp:
                if resp.status_code >= 400:
                    await resp.aread()
                    self._raise_for(resp, "OpenAI-compatible API")
                async for line in resp.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    obj = json.loads(data)
                    for ch in obj.get("choices", []):
                        piece = (ch.get("delta") or {}).get("content")
                        if piece:
                            yield piece

    async def list_models(self) -> list[str]:
        async with httpx.AsyncClient(timeout=httpx.Timeout(10.0)) as client:
            resp = await client.get(f"{self.base}/models", headers=self._headers())
            self._raise_for(resp, "OpenAI-compatible API")
            return sorted(m["id"] for m in resp.json().get("data", []))


class AnthropicProvider(BaseProvider):
    name = "anthropic"

    @property
    def base(self) -> str:
        return (self.cfg.get("base_url") or "https://api.anthropic.com").rstrip("/")

    def _headers(self) -> dict[str, str]:
        return {"x-api-key": self.cfg["api_key"], "anthropic-version": "2023-06-01", "content-type": "application/json"}

    async def stream(self, system, messages, *, temperature=None, max_tokens=None):
        payload = {
            "model": self.model, "system": system, "stream": True, "max_tokens": self._max(max_tokens),
            "temperature": self._temp(temperature),
            "messages": [{"role": m.role, "content": m.content} for m in messages],
        }
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            async with client.stream("POST", f"{self.base}/v1/messages", json=payload, headers=self._headers()) as resp:
                if resp.status_code >= 400:
                    await resp.aread()
                    self._raise_for(resp, "Anthropic")
                async for line in resp.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    obj = json.loads(line[5:].strip() or "{}")
                    if obj.get("type") == "content_block_delta" and obj.get("delta", {}).get("type") == "text_delta":
                        yield obj["delta"]["text"]
                    elif obj.get("type") == "error":
                        raise LLMError(f"Anthropic: {obj.get('error', {}).get('message')}")

    async def list_models(self) -> list[str]:
        async with httpx.AsyncClient(timeout=httpx.Timeout(10.0)) as client:
            resp = await client.get(f"{self.base}/v1/models?limit=100", headers=self._headers())
            self._raise_for(resp, "Anthropic")
            return sorted(m["id"] for m in resp.json().get("data", []))


_CLASSES = {"ollama": OllamaProvider, "gemini": GeminiProvider, "openai": OpenAICompatibleProvider,
            "anthropic": AnthropicProvider}


def build_provider(name: str, overrides: dict[str, Any] | None = None, *, require_consent: bool = True) -> BaseProvider:
    if name not in PROVIDERS:
        raise AppError(f"Unknown provider '{name}'")
    cfg = provider_config(name)
    cfg.update({k: v for k, v in (overrides or {}).items() if v not in (None, "")})
    if name in CLOUD_PROVIDERS:
        if not cfg.get("api_key") and not (name == "openai" and "localhost" in (cfg.get("base_url") or "")):
            raise AppError(f"No API key configured for {name}. Add one in Settings → AI Models.", status_code=400)
        if require_consent and not cfg.get("cloud_consent"):
            raise AppError(
                f"Sending code context to {name} requires your consent. Enable it in Settings → AI Models.",
                status_code=403,
            )
    if not cfg.get("model"):
        raise AppError(f"No model configured for {name}")
    return _CLASSES[name](cfg)


def get_llm(purpose: str = "chat", provider: str | None = None, model: str | None = None) -> BaseProvider:
    """Resolve the provider for a purpose: explicit override → analysis provider → active provider."""
    ai = get_section("ai")
    name = provider or (ai.get("analysis_provider") if purpose == "analysis" and ai.get("analysis_provider") else None) or ai["active_provider"]
    return build_provider(name, {"model": model} if model else None)
