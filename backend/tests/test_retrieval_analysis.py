"""Retrieval (vector/BM25/graph/hybrid), citations and the analysis features on the sample repo."""
from app.rag.context import AssembledContext, validate_citations
from app.retrieval.bm25 import BM25Index, tokenize
from app.retrieval.classifier import classify


def _files(res):
    return [c["file_path"] for c in res["chunks"]]


def test_tokenizer_splits_identifiers():
    toks = tokenize("validateToken get_user_by_id HTTPServer")
    assert {"validatetoken", "validate", "token", "get_user_by_id", "user", "http", "server"} <= set(toks)


def test_bm25_ranks_exact_symbol_first():
    idx = BM25Index([("a", "def validate_token(t): pass", {"symbol_name": "validate_token"}),
                     ("b", "def other(): token = 1", {"symbol_name": "other"})])
    assert idx.search("validate_token")[0][0] == "a"


def test_classifier_strategies():
    assert classify("What calls validateToken?").intent == "callers"
    assert classify("What happens when a user submits a login form?").intent == "flow"
    assert classify("Where is authentication implemented?").intent in {"locate", "auth"}
    s = classify("what calls `validate_token`?", known_symbol=lambda n: n == "validate_token")
    assert s.entities == ["validate_token"] and s.graph_direction == "in"


def test_keyword_vector_graph_modes(client, sample_repo):
    rid = sample_repo["id"]
    kw = client.post(f"/api/repositories/{rid}/search", json={"query": "decode_token", "mode": "keyword"}).json()
    assert _files(kw)[0] == "backend/app/security/tokens.py"
    vec = client.post(f"/api/repositories/{rid}/search", json={"query": "check the HMAC signature of a token", "mode": "vector"}).json()
    assert "backend/app/security/tokens.py" in _files(vec)[:3]
    gr = client.post(f"/api/repositories/{rid}/search", json={"query": "What calls validate_token?", "mode": "graph"}).json()
    assert gr["strategy"]["intent"] == "callers"
    names = {c["symbol_name"] for c in gr["chunks"]}
    assert {"get_user", "test_validate_token_roundtrip"} <= names
    assert any(f["type"] == "CALLS" and f["target"] == "validate_token" for f in gr["graph_facts"])


def test_hybrid_multi_hop_flow(client, sample_repo):
    res = client.post(f"/api/repositories/{sample_repo['id']}/search",
                      json={"query": "What happens when a user submits a login form?", "top_k": 10, "rerank": True}).json()
    files = set(_files(res))
    assert {"frontend/src/LoginForm.tsx", "backend/app/services/auth.py"} <= files
    assert res["graph_depth_used"] >= 2  # multi-hop
    assert "rerank" in res["timings_ms"]
    assert any(c["rerank_score"] is not None for c in res["chunks"])


def test_metadata_filters(client, sample_repo):
    res = client.post(f"/api/repositories/{sample_repo['id']}/search",
                      json={"query": "login", "mode": "keyword", "filters": {"language": ["typescript", "tsx"]}}).json()
    assert res["chunks"] and all(c["language"] in {"typescript", "tsx"} for c in res["chunks"])


def test_citation_validation(sample_repo):
    ctx = AssembledContext(system="", user_block="", sources=[
        {"marker": "S1", "file_path": "backend/app/main.py", "start_line": 1, "end_line": 5, "symbol": "login", "excerpt": "def login"}],
        facts=[{"marker": "F1", "source": "get_user", "target": "validate_token", "type": "CALLS"}])
    answer = ("The `login` handler authenticates users [S1]. get_user calls validate_token [F1].\n\n"
              "It also uses `backend/app/nothere.py` [S7] and the Speculative: cache may be warm.")
    cites, report = validate_citations(sample_repo["id"], answer, ctx)
    assert [c["marker"] for c in cites] == ["S1", "F1"]
    assert report["invalid_markers"] == ["S7"]
    assert "backend/app/nothere.py" in report["unknown_paths"]
    assert report["speculative_statements"] == 1 and report["status"] == "warnings"


def test_citation_consistency_flags_misused_fact(sample_repo):
    """Regression: real qwen2.5:3b output cited a TESTS fact to claim a CALLS edge that doesn't exist."""
    facts = [
        {"marker": "F1", "source": "get_user", "target": "validate_token", "type": "CALLS"},
        {"marker": "F2", "source": "test_validate_token_roundtrip", "target": "validate_token", "type": "CALLS"},
        {"marker": "F3", "source": "test_validate_token_roundtrip", "target": "validate_token", "type": "TESTS"},
    ]
    ctx = AssembledContext(system="", user_block="", sources=[], facts=facts,
                           source_text={})
    answer = ("The function `validate_token` is called by the `get_user` function in `backend/app/main.py:24`. "
              "This is explicitly stated in the graph fact [F1].\n\n"
              "Additionally, `validate_token` is tested in `test_validate_token_roundtrip` [F2].\n\n"
              "Inferred: The function `validate_token` is also called by the `authenticate` method in "
              "`backend/app/services/auth.py:27`, as indicated in the graph fact [F3].")
    _, report = validate_citations(sample_repo["id"], answer, ctx)
    assert report["suspect_markers"] == ["F3"], report["mismatched_citations"]
    assert "authenticate" in report["mismatched_citations"][0]["reason"]
    assert report["status"] == "warnings"


def test_citation_consistency_checks_source_text(sample_repo):
    ctx = AssembledContext(system="", user_block="", facts=[], sources=[
        {"marker": "S1", "file_path": "backend/app/security/tokens.py", "start_line": 19, "end_line": 27, "symbol": "decode_token", "excerpt": ""}],
        source_text={"S1": "def decode_token(token: str) -> dict | None:\n    if not hmac.compare_digest(_sign(body.encode()), signature):"})
    ok = "`decode_token` calls `_sign` to verify the signature [S1]."
    bad = "`decode_token` calls `create_token` before comparing [S1]."
    assert validate_citations(sample_repo["id"], ok, ctx)[1]["suspect_markers"] == []
    assert validate_citations(sample_repo["id"], bad, ctx)[1]["suspect_markers"] == ["S1"]


def _node(client, rid, name, kind=None):
    items = client.get(f"/api/repositories/{rid}/graph/search", params={"q": name, **({"kinds": [kind]} if kind else {})}).json()["items"]
    return next(i for i in items if i["name"] == name)


def test_impact_analysis(client, sample_repo):
    rid = sample_repo["id"]
    node = _node(client, rid, "validate_token", "Function")
    rep = client.post(f"/api/repositories/{rid}/impact-analysis", json={"node_id": node["id"]}).json()
    direct = {d["qualified_name"] for d in rep["direct_dependents"]}
    assert {"get_user", "test_validate_token_roundtrip"} <= direct
    assert any(a["name"] == "GET /api/users/{user_id}" for a in rep["affected_apis"])
    assert any(t["name"] == "test_validate_token_roundtrip" and t["direct"] for t in rep["related_tests"])
    assert rep["risk"]["level"] in {"low", "medium", "high", "critical"} and rep["risk"]["signals"]
    assert "not confirmed" in rep["risk"]["note"]
    # a file target includes everything it defines
    f = _node(client, rid, "tokens.py", "File")
    frep = client.post(f"/api/repositories/{rid}/impact-analysis", json={"node_id": f["id"]}).json()
    assert "backend/app/services/auth.py" in frep["affected_files"]
    stored = client.get(f"/api/repositories/{rid}/reports", params={"kind": "impact"}).json()["items"]
    assert any(s["id"] == rep["report_id"] for s in stored)
    assert client.post(f"/api/repositories/{rid}/impact-analysis", json={"node_id": "nope"}).status_code == 404


def test_execution_flow(client, sample_repo):
    rid = sample_repo["id"]
    entries = client.post(f"/api/repositories/{rid}/execution-flow/entry-points", json={"query": "login"}).json()["items"]
    assert entries and entries[0]["kind"] == "ApiEndpoint"
    flow = client.post(f"/api/repositories/{rid}/execution-flow", json={"entry_id": entries[0]["id"]}).json()
    names = [s["node"]["qualified_name"] for s in flow["steps"]]
    assert names[0] == "POST /api/login" and names[1] == "login"
    for expected in ("AuthService.authenticate", "UserRepository.find_by_username", "create_token", "User"):
        assert expected in names
    read = next(s for s in flow["steps"] if s["node"]["qualified_name"] == "User")
    assert read["via"]["type"] == "READS_FROM"
    by_query = client.post(f"/api/repositories/{rid}/execution-flow", json={"query": "register users"}).json()
    assert by_query["steps"]


def test_bug_investigation(client, sample_repo):
    trace = '''Traceback (most recent call last):
  File "/srv/app/backend/app/main.py", line 23, in get_user
    claims = validate_token(authorization.removeprefix("Bearer "))
  File "/srv/app/backend/app/services/auth.py", line 15, in validate_token
    claims = decode_token(token)
  File "/srv/app/backend/app/security/tokens.py", line 21, in decode_token
    body, signature = token.rsplit(".", 1)
  File "/usr/lib/python3.12/json/__init__.py", line 346, in loads
ValueError: not enough values to unpack (expected 2, got 1)'''
    rep = client.post(f"/api/repositories/{sample_repo['id']}/bug-investigation",
                      json={"description": "GET user fails with 500", "stack_trace": trace}).json()
    mapped = [(f["repo_path"], (f["symbol"] or {}).get("name")) for f in rep["frames"]]
    assert ("backend/app/main.py", "get_user") in mapped
    assert ("backend/app/security/tokens.py", "decode_token") in mapped
    assert rep["in_repo_frames"] == 3  # the stdlib frame is outside the repository
    assert rep["errors"][-1]["type"] == "ValueError"
    assert any(t["name"] == "test_validate_token_roundtrip" for t in rep["tests"])


def test_documentation_and_health(client, sample_repo):
    rid = sample_repo["id"]
    doc = client.get(f"/api/repositories/{rid}/documentation").json()
    assert "`/api/login`" in doc["sections"]["api"] and "`login`" in doc["sections"]["api"]
    assert "JWT_SECRET" in doc["sections"]["setup"] and "super-secret" not in str(doc)
    assert "Read by" in doc["sections"]["database"]
    md = client.get(f"/api/repositories/{rid}/documentation/export")
    assert md.status_code == 200 and md.headers["content-type"].startswith("text/markdown")
    health = client.get(f"/api/repositories/{rid}/architecture-health").json()
    assert any(f["category"] == "cycles" for f in health["findings"])
    assert 0 <= health["score"] <= 100


def test_evaluation_lab_retrieval_and_graph_metrics(client, sample_repo):
    rid = sample_repo["id"]
    qs = client.get(f"/api/repositories/{rid}/eval/questions").json()["items"]
    builtin = [q["id"] for q in qs if q["builtin"]][:4]
    run = client.post(f"/api/repositories/{rid}/eval/run", json={"question_ids": builtin, "k": 5}).json()
    assert set(run["summary"]) == {"vector", "keyword", "graph", "hybrid"}
    for mode, s in run["summary"].items():
        assert s["questions"] == 4 and s["recall@5"] is not None and s["latency_ms"] is not None
        assert s["faithfulness"] is None  # no LLM run requested → no fabricated scores
    assert run["summary"]["hybrid"]["recall@5"] >= 0.6
    gm = client.get(f"/api/repositories/{rid}/eval/graph-metrics", params={"dataset": "demo_shop"}).json()
    assert gm["relationship_recall"] >= 0.9, gm["missing_edges"]
    assert gm["relationship_precision"] >= 0.8, gm["unexpected_edges"]
    assert gm["entity_extraction_accuracy"] == 1.0
    assert gm["dependency_path_accuracy"] == 1.0, gm["paths"]
    custom = client.post(f"/api/repositories/{rid}/eval/questions", json={"question": "Where are passwords hashed?",
                                                                         "expected_files": ["backend/app/services/auth.py"]})
    assert custom.status_code == 201
