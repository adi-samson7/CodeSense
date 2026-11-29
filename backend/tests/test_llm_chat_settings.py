"""LLM providers (protocol parsing), chat streaming, custom API keys and consent enforcement.

The remote LLM servers are simulated with httpx.MockTransport; everything else is real."""
import asyncio
import json

import httpx
import pytest

from app.llm import providers
from app.llm.providers import Message


class Recorder:
    def __init__(self):
        self.requests: list[httpx.Request] = []


def _install(monkeypatch, handler):
    rec = Recorder()

    def wrapped(request: httpx.Request):
        rec.requests.append(request)
        return handler(request)

    real = httpx.AsyncClient

    class _Client(real):
        def __init__(self, *a, **kw):
            kw["transport"] = httpx.MockTransport(wrapped)
            super().__init__(*a, **kw)

    monkeypatch.setattr(providers.httpx, "AsyncClient", _Client)
    return rec


def _sse(events: list[dict]) -> bytes:
    return "".join(f"data: {json.dumps(e)}\n\n" for e in events).encode()


ANSWER = ("`validate_token` is called by `get_user` [S1] and by a test [F1].\n\n"
          "Inferred: callers must strip the Bearer prefix first [S1].")


def ollama_handler(request: httpx.Request):
    if request.url.path == "/api/tags":
        return httpx.Response(200, json={"models": [{"name": "qwen2.5:3b"}]})
    if request.url.path == "/api/chat":
        body = json.loads(request.content)
        assert body["stream"] is True and body["messages"][0]["role"] == "system"
        pieces = [ANSWER[:30], ANSWER[30:]]
        lines = [json.dumps({"message": {"content": p}, "done": False}) for p in pieces] + [json.dumps({"done": True})]
        return httpx.Response(200, content="\n".join(lines).encode())
    return httpx.Response(404)


def test_ollama_stream_parsing(monkeypatch):
    _install(monkeypatch, ollama_handler)
    p = providers.OllamaProvider({"model": "qwen2.5:3b", "base_url": "http://ollama"})
    assert asyncio.run(p.complete("sys", [Message("user", "hi")])) == ANSWER


def test_gemini_stream_and_models(monkeypatch):
    def handler(req: httpx.Request):
        assert req.headers["x-goog-api-key"] == "AIzaTEST"
        if req.url.path.endswith("/models"):
            return httpx.Response(200, json={"models": [{"name": "models/gemini-x", "supportedGenerationMethods": ["generateContent"]},
                                                        {"name": "models/embed", "supportedGenerationMethods": ["embedContent"]}]})
        assert ":streamGenerateContent" in req.url.path and req.url.params["alt"] == "sse"
        body = json.loads(req.content)
        assert body["systemInstruction"]["parts"][0]["text"] == "sys"
        return httpx.Response(200, content=_sse([
            {"candidates": [{"content": {"parts": [{"text": "Hello "}]}}]},
            {"candidates": [{"content": {"parts": [{"text": "thinking", "thought": True}, {"text": "world"}]}}]},
        ]))
    _install(monkeypatch, handler)
    p = providers.GeminiProvider({"model": "gemini-x", "api_key": "AIzaTEST"})
    assert asyncio.run(p.complete("sys", [Message("user", "hi")])) == "Hello world"
    assert asyncio.run(p.list_models()) == ["gemini-x"]


def test_openai_compatible_and_anthropic(monkeypatch):
    def handler(req: httpx.Request):
        if req.url.host == "api.example.com":
            assert req.headers["authorization"] == "Bearer sk-test"
            return httpx.Response(200, content=b'data: {"choices":[{"delta":{"content":"A"}}]}\n\ndata: {"choices":[{"delta":{"content":"B"}}]}\n\ndata: [DONE]\n\n')
        assert req.headers["x-api-key"] == "ant-test" and req.headers["anthropic-version"]
        return httpx.Response(200, content=_sse([
            {"type": "message_start"}, {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "C"}},
            {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "D"}}, {"type": "message_stop"}]))
    _install(monkeypatch, handler)
    o = providers.OpenAICompatibleProvider({"model": "m", "api_key": "sk-test", "base_url": "https://api.example.com/v1"})
    assert asyncio.run(o.complete("s", [Message("user", "x")])) == "AB"
    a = providers.AnthropicProvider({"model": "claude-sonnet-5-5", "api_key": "ant-test"})
    assert asyncio.run(a.complete("s", [Message("user", "x")])) == "CD"


def test_provider_error_mapping(monkeypatch):
    _install(monkeypatch, lambda req: httpx.Response(401, json={"error": {"message": "API key not valid"}}))
    p = providers.GeminiProvider({"model": "g", "api_key": "bad"})
    with pytest.raises(providers.LLMError, match="authentication failed"):
        asyncio.run(p.complete("s", [Message("user", "x")]))


def test_ollama_unreachable_is_service_unavailable(monkeypatch):
    def handler(req):
        raise httpx.ConnectError("refused")
    _install(monkeypatch, handler)
    p = providers.OllamaProvider({"model": "m", "base_url": "http://nowhere"})
    with pytest.raises(providers.ServiceUnavailable):
        asyncio.run(p.complete("s", [Message("user", "x")]))


def _parse_sse(text: str) -> list[tuple[str, dict]]:
    out = []
    for block in text.strip().split("\n\n"):
        lines = dict(l.split(": ", 1) for l in block.splitlines() if ": " in l)
        if "event" in lines:
            out.append((lines["event"], json.loads(lines["data"])))
    return out


def test_chat_streams_grounded_answer_without_secrets(client, sample_repo, monkeypatch):
    rec = _install(monkeypatch, ollama_handler)
    rid = sample_repo["id"]
    with client.stream("POST", f"/api/repositories/{rid}/chat", json={"message": "What calls validate_token?"}) as r:
        assert r.status_code == 200
        events = _parse_sse("".join(r.iter_text()))
    kinds = [e for e, _ in events]
    assert kinds[0] == "session" and kinds[1] == "meta" and kinds[-1] == "done" and "token" in kinds
    meta = events[1][1]
    assert meta["strategy"]["intent"] == "callers" and meta["sources"]
    done = events[-1][1]
    assert done["answer"] == ANSWER
    assert [c["marker"] for c in done["citations"]] == ["S1", "F1"]
    assert done["validation"]["inferred_statements"] == 1 and done["validation"]["invalid_markers"] == []
    # the prompt sent to the LLM contains retrieved context but never secret values
    sent = json.loads(rec.requests[-1].content)
    prompt = sent["messages"][-1]["content"]
    assert "SOURCES:" in prompt and "GRAPH FACTS:" in prompt
    assert "super-secret-value" not in prompt and "hunter2" not in prompt
    # persisted + regenerate + clear
    sid = done["session_id"]
    msgs = client.get(f"/api/repositories/{rid}/chat/sessions/{sid}").json()["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant"] and msgs[1]["citations"]
    with client.stream("POST", f"/api/repositories/{rid}/chat", json={"session_id": sid, "regenerate": True}) as r:
        _ = "".join(r.iter_text())
    msgs = client.get(f"/api/repositories/{rid}/chat/sessions/{sid}").json()["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant"]

    # edit & resend: a later turn is dropped when an earlier prompt is rewritten
    url = f"/api/repositories/{rid}/chat"
    with client.stream("POST", url, json={"session_id": sid, "message": "And who calls get_user?"}) as r:
        _ = "".join(r.iter_text())
    first_id = client.get(f"{url}/sessions/{sid}").json()["messages"][0]["id"]
    edit = {"session_id": sid, "message": "Where is create_token defined?", "edit_message_id": first_id}
    with client.stream("POST", url, json=edit) as r:
        events = _parse_sse("".join(r.iter_text()))
    detail = client.get(f"{url}/sessions/{sid}").json()
    msgs = detail["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    assert msgs[0]["content"] == detail["title"] == "Where is create_token defined?"
    assert dict(events)["session"]["user_message_id"] == msgs[0]["id"] != first_id
    # an unknown id is rejected and nothing is deleted
    assert client.post(url, json={**edit, "edit_message_id": "nope"}).status_code == 404
    assert len(client.get(f"{url}/sessions/{sid}").json()["messages"]) == 2

    assert client.delete(f"/api/repositories/{rid}/chat/sessions/{sid}/messages").status_code == 204
    assert client.get(f"/api/repositories/{rid}/chat/sessions/{sid}").json()["messages"] == []


def test_custom_api_key_encryption_and_consent(client, sample_repo, monkeypatch):
    from app.database.session import SessionLocal
    from app.models.entities import ApplicationSetting

    key = "AIzaSyTEST_KEY_1234567890abcdefghijklmn"
    r = client.put("/api/settings/models", json={"providers": {"gemini": {"api_key": key, "model": "gemini-x"}}})
    assert r.status_code == 200
    g = r.json()["ai"]["providers"]["gemini"]
    assert g["has_api_key"] and key not in json.dumps(r.json()) and g["api_key_masked"].startswith("AIza")
    with SessionLocal() as db:
        stored = json.dumps(db.get(ApplicationSetting, "ai").value)
    assert key not in stored  # encrypted at rest

    r = client.put("/api/settings/models", json={"active_provider": "gemini"})
    assert r.status_code == 400 and "Confirm" in r.json()["error"]["message"]
    # chat with an explicit cloud provider override is refused without consent
    r = client.post(f"/api/repositories/{sample_repo['id']}/chat", json={"message": "hi", "provider": "gemini"})
    assert r.status_code == 403

    r = client.put("/api/settings/models", json={"active_provider": "gemini", "cloud_consent": {"gemini": True}})
    assert r.status_code == 200 and r.json()["ai"]["active_provider"] == "gemini"

    def gemini(req: httpx.Request):
        assert req.headers["x-goog-api-key"] == key
        if req.url.path.endswith("/models"):
            return httpx.Response(200, json={"models": [{"name": "models/gemini-x", "supportedGenerationMethods": ["generateContent"]}]})
        return httpx.Response(200, content=_sse([{"candidates": [{"content": {"parts": [{"text": "Auth lives in auth.py [S1]."}]}}]}]))
    _install(monkeypatch, gemini)
    t = client.post("/api/settings/providers/gemini/test").json()
    assert t["ok"] and t["models"] == ["gemini-x"] and t["model_available"]
    with client.stream("POST", f"/api/repositories/{sample_repo['id']}/chat", json={"message": "Where is authentication implemented?"}) as r:
        events = _parse_sse("".join(r.iter_text()))
    assert events[1][1]["provider"] == "gemini" and events[-1][0] == "done"

    # analysis can use a different provider than chat
    client.put("/api/settings/models", json={"active_provider": "ollama", "analysis_provider": "gemini"})
    from app.llm.providers import get_llm
    assert get_llm("analysis").name == "gemini" and get_llm("chat").name == "ollama"

    # clearing the key
    r = client.put("/api/settings/models", json={"providers": {"gemini": {"api_key": ""}}, "analysis_provider": ""})
    assert not r.json()["ai"]["providers"]["gemini"]["has_api_key"]
    t = client.post("/api/settings/providers/gemini/test").json()
    assert not t["ok"] and "No API key" in t["error"]


def test_unsaved_key_can_be_tested(client, monkeypatch):
    _install(monkeypatch, lambda req: httpx.Response(200, json={"data": [{"id": "gpt-x"}]}))
    t = client.post("/api/settings/providers/openai/test", json={"api_key": "sk-unsaved", "model": "gpt-x"}).json()
    assert t["ok"] and t["model_available"]
    assert not client.get("/api/settings/models").json()["ai"]["providers"]["openai"]["has_api_key"]


def test_report_narrative_streams_and_saves(client, sample_repo, monkeypatch):
    _install(monkeypatch, ollama_handler)
    rid = sample_repo["id"]
    items = client.get(f"/api/repositories/{rid}/graph/search", params={"q": "create_token"}).json()["items"]
    node = next(i for i in items if i["name"] == "create_token")
    rep = client.post(f"/api/repositories/{rid}/impact-analysis", json={"node_id": node["id"]}).json()
    with client.stream("POST", f"/api/repositories/{rid}/reports/{rep['report_id']}/explain") as r:
        events = _parse_sse("".join(r.iter_text()))
    assert events[-1][0] == "done"
    saved = client.get(f"/api/repositories/{rid}/reports/{rep['report_id']}").json()
    assert saved["result"]["narrative"]["text"] == ANSWER


def test_api_validation_and_errors(client, sample_repo):
    r = client.post("/api/repositories/import", json={"source_type": "ftp"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error"
    assert client.get("/api/repositories/doesnotexist").status_code == 404
    r = client.post("/api/repositories/import", json={"source_type": "github", "url": "https://evil.com/x/y"})
    assert r.status_code == 400 and "github.com" in r.json()["error"]["message"]
    r = client.get(f"/api/repositories/{sample_repo['id']}/graph", params={"view": "custom", "node_kinds": ["Bogus"]})
    assert r.status_code == 422
    r = client.post(f"/api/repositories/{sample_repo['id']}/search", json={"query": ""})
    assert r.status_code == 422


def test_health_and_settings_sections(client):
    h = client.get("/api/health").json()
    assert h["components"]["sqlite"]["status"] == "ok" and h["components"]["vector"]["status"] == "ok"
    assert h["components"]["graph"]["backend"] == "embedded"
    idx = client.put("/api/settings/indexing", json={"max_file_size_kb": 256}).json()
    assert idx["max_file_size_kb"] == 256
    assert client.put("/api/settings/indexing", json={"max_file_size_kb": 1}).status_code == 422
    st = client.get("/api/settings/storage").json()
    assert st["counts"]["repositories"] >= 1
    b = client.get("/api/fs/browse").json()
    assert b["directories"]
