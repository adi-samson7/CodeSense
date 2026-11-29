"""End-to-end indexing through the API, incremental updates and repository isolation."""
from pathlib import Path

from tests.conftest import copy_sample, wait_for_index


def test_sample_index_stats(client, sample_repo):
    r = sample_repo
    assert r["status"] == "ready" and r["index_version"] == 1
    assert r["file_count"] >= 15 and r["function_count"] >= 20 and r["class_count"] >= 5
    assert {"Python", "TypeScript", "Java", "Go"} <= set(r["languages"])
    assert r["stats"]["endpoints"] == 4
    assert r["stats"]["vectors_indexed"] > 0
    assert r["stats"]["skipped"]["secret"] >= 1  # backend/.env


def test_files_and_symbols_endpoints(client, sample_repo):
    rid = sample_repo["id"]
    files = client.get(f"/api/repositories/{rid}/files").json()["items"]
    paths = {f["path"] for f in files}
    assert "backend/.env" not in paths and "backend/app/main.py" in paths
    content = client.get(f"/api/repositories/{rid}/files/content", params={"path": "backend/app/security/tokens.py"}).json()
    assert "def create_token" in content["content"]
    assert any(s["name"] == "decode_token" for s in content["symbols"])
    r = client.get(f"/api/repositories/{rid}/files/content", params={"path": "backend/.env"})
    assert r.status_code == 404
    r = client.get(f"/api/repositories/{rid}/files/content", params={"path": "../../etc/passwd"})
    assert r.status_code == 404
    syms = client.get(f"/api/repositories/{rid}/symbols", params={"q": "token", "kind": ["Function"]}).json()
    assert {"validate_token", "create_token", "decode_token"} <= {s["name"] for s in syms["items"]}
    page = client.get(f"/api/repositories/{rid}/symbols", params={"page_size": 5, "page": 2}).json()
    assert page["page"] == 2 and len(page["items"]) == 5 and page["total"] > 10


def test_overview_and_dashboard(client, sample_repo):
    ov = client.get(f"/api/repositories/{sample_repo['id']}/overview").json()
    assert ov["modules"] and ov["analytics"]["cycles"]
    dash = client.get("/api/dashboard").json()
    assert dash["totals"]["repositories"] >= 1 and dash["totals"]["functions"] > 0


def test_incremental_indexing(client):
    root = copy_sample("incremental")
    repo = client.post("/api/repositories/import", json={"source_type": "local", "path": str(root)}).json()
    rid = repo["id"]
    assert wait_for_index(client, rid)["status"].startswith("completed")

    # modify: rename a function; add a file; delete a file; rename a file
    tokens = root / "backend/app/security/tokens.py"
    tokens.write_text(tokens.read_text().replace("def decode_token", "def parse_token").replace("decode_token(", "parse_token("))
    auth = root / "backend/app/services/auth.py"
    auth.write_text(auth.read_text().replace("decode_token", "parse_token"))
    (root / "backend/app/services/audit.py").write_text("def record_event(name: str) -> None:\n    print(name)\n")
    (root / "services/inventory/stock.go").unlink()
    (root / "backend/app/utils/b.py").rename(root / "backend/app/utils/c.py")

    job = client.post(f"/api/repositories/{rid}/index").json()
    done = wait_for_index(client, rid)
    assert done["id"] == job["id"] and done["status"].startswith("completed"), done
    ch = done["stats"]["changes"]
    assert ch["added"] == 2 and ch["deleted"] == 2 and ch["modified"] == 2
    assert done["stats"]["parsed"] == 4  # only changed files were parsed
    assert done["stats"]["dependents_invalidated"] >= 1  # importers of the modified files

    names = {s["name"] for s in client.get(f"/api/repositories/{rid}/symbols", params={"page_size": 500}).json()["items"]}
    assert "parse_token" in names and "decode_token" not in names and "record_event" in names
    assert "Reserve" not in names and "pong" in names
    # stale code is no longer searchable
    res = client.post(f"/api/repositories/{rid}/search", json={"query": "decode_token", "mode": "keyword"}).json()
    assert not any(c["symbol_name"] == "decode_token" for c in res["chunks"])
    assert not any(c["file_path"].endswith("stock.go") for c in res["chunks"])
    res = client.post(f"/api/repositories/{rid}/search", json={"query": "insufficient stock reserve", "mode": "vector"}).json()
    assert not any(c["file_path"].endswith("stock.go") for c in res["chunks"])
    # call graph was re-resolved for the unchanged caller
    hits = client.get(f"/api/repositories/{rid}/graph/search", params={"q": "validate_token"}).json()["items"]
    node = next(h for h in hits if h["name"] == "validate_token")
    detail = client.get(f"/api/repositories/{rid}/graph/node/{node['id']}").json()
    assert any(e["type"] == "CALLS" and e["node"]["name"] == "parse_token" for e in detail["outgoing"])

    # no-op re-index changes nothing
    client.post(f"/api/repositories/{rid}/index")
    again = wait_for_index(client, rid)
    assert again["stats"]["parsed"] == 0 and again["stats"]["chunks_embedded"] == 0
    assert again["stats"]["graph"]["nodes_added"] == 0 and again["stats"]["graph"]["edges_removed"] == 0
    client.delete(f"/api/repositories/{rid}")


def test_repository_isolation(client, sample_repo, tmp_path: Path):
    other = tmp_path / "other"
    other.mkdir()
    (other / "payments.py").write_text("def charge_card(amount: int) -> bool:\n    \"\"\"Charge a credit card.\"\"\"\n    return amount > 0\n")
    o = client.post("/api/repositories/import", json={"source_type": "local", "path": str(other)}).json()
    wait_for_index(client, o["id"])
    a = client.post(f"/api/repositories/{sample_repo['id']}/search", json={"query": "charge credit card payment"}).json()
    assert all(not c["file_path"].endswith("payments.py") for c in a["chunks"])
    b = client.post(f"/api/repositories/{o['id']}/search", json={"query": "validate token authentication"}).json()
    assert all(c["file_path"] == "payments.py" for c in b["chunks"])
    # graph scope
    assert not client.get(f"/api/repositories/{o['id']}/graph/search", params={"q": "validate_token"}).json()["items"]
    # chat sessions are repository scoped
    s = client.post(f"/api/repositories/{sample_repo['id']}/chat/sessions", json={}).json()
    assert client.get(f"/api/repositories/{o['id']}/chat/sessions/{s['id']}").status_code == 404
    # removing a repository removes its data everywhere
    assert client.delete(f"/api/repositories/{o['id']}").status_code == 204
    assert client.get(f"/api/repositories/{o['id']}").status_code == 404


def test_duplicate_local_import_conflict(client, sample_repo):
    r = client.post("/api/repositories/import", json={"source_type": "local", "path": str(sample_repo["root"])})
    assert r.status_code == 409 and r.json()["error"]["code"] == "bad_request"


def test_zip_upload_and_empty_repo(client, tmp_path: Path):
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("mini/app.js", "export function hello() { return 'hi' }\n")
    r = client.post("/api/repositories/import/zip", files={"file": ("mini.zip", buf.getvalue(), "application/zip")})
    assert r.status_code == 201, r.text
    rid = r.json()["id"]
    assert wait_for_index(client, rid)["status"].startswith("completed")
    assert client.get(f"/api/repositories/{rid}").json()["function_count"] == 1
    client.delete(f"/api/repositories/{rid}")

    empty = tmp_path / "empty"
    empty.mkdir()
    e = client.post("/api/repositories/import", json={"source_type": "local", "path": str(empty)}).json()
    job = wait_for_index(client, e["id"])
    assert job["status"].startswith("completed") and client.get(f"/api/repositories/{e['id']}").json()["file_count"] == 0
    client.delete(f"/api/repositories/{e['id']}")


def test_index_stream_sse(client, sample_repo):
    with client.stream("GET", f"/api/repositories/{sample_repo['id']}/index/stream") as r:
        body = "".join(r.iter_text())
    assert "event: progress" in body and "event: end" in body
