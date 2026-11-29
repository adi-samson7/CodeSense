"""Test configuration: isolated data directory, real parsers/graph/vector store/embeddings.

LLM servers are replaced by an httpx MockTransport where needed (see ``fake_llm``)."""
from __future__ import annotations

import os
import shutil
import tempfile
import time
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="codesense_test_"))
os.environ["CODESENSE_DATA_DIR"] = str(_TMP / "data")
os.environ["CODESENSE_ENVIRONMENT"] = "test"
os.environ["CODESENSE_GRAPH_BACKEND"] = "embedded"
os.environ.pop("CODESENSE_QDRANT_URL", None)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SAMPLE = PROJECT_ROOT / "samples" / "demo_shop"


@pytest.fixture(scope="session")
def client():
    from app.main import app

    with TestClient(app) as c:
        # keep the suite fast: reranker is exercised explicitly in one test
        c.put("/api/settings/models", json={"reranker_enabled": False})
        yield c


def wait_for_index(client: TestClient, repo_id: str, timeout: float = 300) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        st = client.get(f"/api/repositories/{repo_id}/index/status").json()
        job = st["job"]
        if job and job["status"] not in {"queued", "running"}:
            return job
        time.sleep(0.3)
    raise TimeoutError("indexing did not finish")


def copy_sample(dest_name: str) -> Path:
    dest = _TMP / "repos" / dest_name
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(SAMPLE, dest)
    # Fake secrets and ignored files for the exclusion tests. They are git-ignored, so create them here
    # to keep those tests meaningful on a fresh clone.
    (dest / "backend" / ".env").write_text("JWT_SECRET=super-secret-value\nDATABASE_URL=postgres://admin:hunter2@db/shop\n")
    (dest / "ignored_dir").mkdir(exist_ok=True)
    (dest / "ignored_dir" / "skip.py").write_text("print('should be ignored')\n")
    return dest


@pytest.fixture(scope="session")
def sample_repo(client) -> dict:
    path = copy_sample("demo_shop")
    r = client.post("/api/repositories/import", json={"source_type": "local", "path": str(path), "name": "demo"})
    assert r.status_code == 201, r.text
    repo = r.json()
    job = wait_for_index(client, repo["id"])
    assert job["status"] in {"completed", "completed_with_warnings"}, job
    return {**client.get(f"/api/repositories/{repo['id']}").json(), "root": path}


def pytest_sessionfinish(session, exitstatus):
    try:
        from app.retrieval import vector_store

        if vector_store._client is not None:
            vector_store._client.close()
    except Exception:
        pass
    shutil.rmtree(_TMP, ignore_errors=True)
