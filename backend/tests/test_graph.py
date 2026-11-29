from pathlib import Path

from app.graph.analytics import compute_analytics, find_cycles
from app.graph.builder import FileRecord, build_graph
from app.graph.model import stable_id
from app.graph.store import EmbeddedGraphStore
from app.ingestion.scanner import scan_repository
from app.parsers import parse_file
from app.parsers.base import FileExtraction
from tests.conftest import SAMPLE


def _records(root: Path) -> list[FileRecord]:
    out = []
    for f in scan_repository(root).files:
        src = f.abs_path.read_text(encoding="utf-8")
        out.append(FileRecord(f.path, f.language, src.count("\n") + 1, parse_file(src, f.path, f.language)))
    return out


def _edges(g, etype=None):
    res = {}
    for e in g.edges.values():
        if etype and e.type != etype:
            continue
        s, t = g.nodes[e.source], g.nodes[e.target]
        res[(s.props.get("qualified_name") or s.name, e.type, t.props.get("qualified_name") or t.name)] = e
    return res


def test_call_resolution_on_sample():
    g = build_graph("r1", "demo", _records(SAMPLE))
    calls = _edges(g, "CALLS")
    assert calls[("AuthService.authenticate", "CALLS", "UserRepository.find_by_username")].resolution == "qualified"  # via typed self.repo
    assert calls[("login", "CALLS", "AuthService.authenticate")].resolution == "qualified"  # via local var type
    assert calls[("validate_token", "CALLS", "decode_token")].resolution == "exact"  # imported name
    assert calls[("Greeter.greet", "CALLS", "Greeter.format")].resolution == "qualified"  # java implicit this
    assert ("LoginForm.handleSubmit", "CALLS", "login") in calls  # tsx → ts import


def test_endpoints_handlers_and_frontend_links():
    g = build_graph("r1", "demo", _records(SAMPLE))
    e = _edges(g)
    assert ("login", "HANDLES", "POST /api/login") in e
    assert ("handleReserve", "HANDLES", "ANY /inventory/reserve") in e  # go route registration
    ref = e[("getUser", "REFERENCES", "GET /api/users/{user_id}")]
    assert ref.resolution == "heuristic" and ref.method == "url_match"


def test_db_env_inheritance_tests():
    g = build_graph("r1", "demo", _records(SAMPLE))
    e = _edges(g)
    assert ("UserRepository.find_by_username", "READS_FROM", "User") in e
    assert ("User", "USES", "users") in e  # __tablename__
    assert ("Greeter", "IMPLEMENTS", "Greeting") in e
    assert ("test_validate_token_roundtrip", "TESTS", "validate_token") in e
    assert ("tokens.py", "REFERENCES", "JWT_SECRET") in e
    assert not any(t == "FakeRepo" and r == "TESTS" for (_, r, t) in e)  # same-file helpers aren't "tested"


def test_unresolved_imports_and_external_deps(tmp_path: Path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("")
    (tmp_path / "pkg" / "a.py").write_text("from . import missing\nfrom pkg.nothere import x\nimport requests\n\ndef f():\n    requests.get('http://x')\n    mystery()\n")
    g = build_graph("r2", "t", _records(tmp_path))
    kinds = {n.kind for n in g.nodes.values()}
    assert "Import" in kinds  # unresolved internal import kept as unresolved node
    assert any(n.kind == "ExternalDependency" and n.name == "requests" for n in g.nodes.values())
    f = next(n for n in g.nodes.values() if n.name == "f")
    assert "mystery" in f.props["unresolved_calls"]
    assert not any(e.type == "CALLS" and e.source == f.id for e in g.edges.values())  # never fabricated


def test_duplicate_symbols_get_distinct_ids(tmp_path: Path):
    (tmp_path / "d.py").write_text("def f():\n    return 1\n\ndef f():\n    return 2\n")
    g = build_graph("r3", "t", _records(tmp_path))
    fs = [n for n in g.nodes.values() if n.name == "f"]
    assert len(fs) == 2 and fs[0].id != fs[1].id


def test_ambiguous_names_stay_unresolved(tmp_path: Path):
    (tmp_path / "a.py").write_text("class A:\n    def save(self):\n        pass\n")
    (tmp_path / "b.py").write_text("class B:\n    def save(self):\n        pass\n")
    (tmp_path / "c.py").write_text("def run(x):\n    x.save()\n")
    g = build_graph("r4", "t", _records(tmp_path))
    run = next(n for n in g.nodes.values() if n.name == "run")
    assert not any(e.type == "CALLS" and e.source == run.id for e in g.edges.values())


def test_stable_ids_are_repo_scoped():
    assert stable_id("a", "File", "x.py") == stable_id("a", "File", "x.py")
    assert stable_id("a", "File", "x.py") != stable_id("b", "File", "x.py")
    g1 = build_graph("repoA", "demo", _records(SAMPLE))
    g2 = build_graph("repoB", "demo", _records(SAMPLE))
    assert not set(g1.nodes) & set(g2.nodes)


def test_circular_import_detection():
    g = build_graph("r1", "demo", _records(SAMPLE))
    import networkx as nx
    mg = nx.MultiDiGraph()
    for n in g.nodes.values():
        mg.add_node(n.id, **n.as_dict())
    for e in g.edges.values():
        mg.add_edge(e.source, e.target, key=e.type, **e.as_dict("r1"))
    cycles = find_cycles(mg)
    assert any({c["file_path"] for c in cyc} == {"backend/app/utils/a.py", "backend/app/utils/b.py"} for cyc in cycles)
    a = compute_analytics(mg)
    assert a["most_called_functions"] and a["dependency_depth"]["max_depth"] >= 1


def test_store_sync_removes_stale_and_supports_paths(client, tmp_path: Path):
    from app.database.session import SessionLocal
    from app.models.entities import Repository

    with SessionLocal() as db:
        db.add(Repository(id="graphtest", name="g", source_type="local", source="x", local_path=str(tmp_path)))
        db.commit()
    (tmp_path / "a.py").write_text("from b import g\n\ndef f():\n    return g()\n")
    (tmp_path / "b.py").write_text("def g():\n    return 1\n\ndef old():\n    return 2\n")
    store = EmbeddedGraphStore()
    s1 = store.sync("graphtest", build_graph("graphtest", "g", _records(tmp_path)))
    assert s1["nodes_added"] > 0 and s1["nodes_removed"] == 0
    s_again = store.sync("graphtest", build_graph("graphtest", "g", _records(tmp_path)))
    assert s_again["nodes_added"] == 0 and s_again["nodes_updated"] == 0 and s_again["edges_added"] == 0
    (tmp_path / "b.py").write_text("def g():\n    return 1\n")  # remove old()
    s2 = store.sync("graphtest", build_graph("graphtest", "g", _records(tmp_path)))
    assert s2["nodes_removed"] >= 1
    assert not store.search("graphtest", "old", kinds=["Function"])
    f = store.search("graphtest", "f", kinds=["Function"])[0]
    gg = store.search("graphtest", "g", kinds=["Function"])[0]
    path = store.shortest_path("graphtest", f["id"], gg["id"], directed=True)
    assert path and path["length"] == 1 and path["edges"][0]["type"] == "CALLS"
    nb = store.neighbors("graphtest", [gg["id"]], direction="in", edge_types=["CALLS"])
    assert {n["name"] for n in nb["nodes"]} == {"f", "g"}
    store.delete_repo("graphtest")
    assert store.counts("graphtest")["total_nodes"] == 0


def test_empty_extraction_graph():
    g = build_graph("r5", "empty", [FileRecord("x.py", "python", 0, FileExtraction(language="python"))])
    assert any(n.kind == "File" for n in g.nodes.values())
