"""Documentation generator. Every deterministic section is derived from the index and carries
source references; narrative sections are produced by the LLM separately (grounded + cited)."""
from __future__ import annotations

from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from sqlalchemy import select

from app.database.session import SessionLocal
from app.graph.analytics import compute_analytics
from app.graph.store import get_graph_store
from app.models.entities import CodeSymbol, IndexedFile, Repository

SECTIONS = ["overview", "architecture", "modules", "api", "database", "dependencies", "setup", "symbols"]
NARRATIVE_PROMPTS = {
    "overview": "Write a concise project overview: purpose, main capabilities and the main components.",
    "architecture": "Describe the architecture: layers/modules, how they depend on each other, and how requests flow between frontend, backend and data stores.",
    "modules": "Document the main modules: responsibility of each and the key functions/classes they expose.",
    "api": "Document the HTTP API: each endpoint, what its handler does, inputs and outputs.",
    "database": "Document the data model: models/tables, their fields and which functions read or write them.",
    "setup": "Write setup instructions based only on the manifests, configuration files and README present.",
    "flows": "Document the most important execution flows (e.g. authentication) step by step.",
}
SETUP_FILES = ["README.md", "readme.md", "package.json", "requirements.txt", "pyproject.toml", "setup.py", "Pipfile",
               "go.mod", "Cargo.toml", "pom.xml", "build.gradle", "Gemfile", "composer.json", "Dockerfile",
               "docker-compose.yml", "docker-compose.yaml", "Makefile", ".env.example"]


def _ref(path: str | None, line: int | None) -> str:
    return f"{path}:{line}" if path and line else (path or "")


def generate_reference_docs(repo_id: str) -> dict[str, Any]:
    store = get_graph_store()
    g = store.nx_graph(repo_id)
    with SessionLocal() as db:
        repo = db.get(Repository, repo_id)
        files = db.scalars(select(IndexedFile).where(IndexedFile.repo_id == repo_id)).all()
        symbols = db.scalars(select(CodeSymbol).where(CodeSymbol.repo_id == repo_id)).all()
        root = Path(repo.local_path)
        name = repo.name
        languages = repo.languages or {}

    sections: dict[str, str] = {}
    by_dir: dict[str, list] = defaultdict(list)
    for f in files:
        by_dir[f.path.rsplit("/", 1)[0] if "/" in f.path else "."].append(f)
    sym_by_file: dict[str, list] = defaultdict(list)
    for s in symbols:
        sym_by_file[s.file_path].append(s)

    # overview (facts only)
    lang_line = ", ".join(f"{k} ({v['files']} files)" for k, v in list(languages.items())[:8])
    kinds = Counter(s.kind for s in symbols)
    sections["overview"] = (
        f"# {name}\n\n**Languages:** {lang_line or 'n/a'}\n\n"
        f"**Indexed:** {len(files)} files · {kinds['Function'] + kinds['Method']} functions/methods · "
        f"{kinds['Class'] + kinds['Interface']} classes/interfaces · {kinds['ApiEndpoint']} API endpoints · "
        f"{kinds['DatabaseModel']} database models · {kinds['Test']} tests\n"
    )

    # architecture
    analytics = compute_analytics(g)
    lines = ["## Architecture (from the dependency graph)\n"]
    module_edges = [(g.nodes[u]["name"], g.nodes[v]["name"], d.get("props", {}).get("weight", 1))
                    for u, v, d in g.edges(data=True) if d["type"] == "DEPENDS_ON" and g.nodes[u]["kind"] == "Module"]
    if module_edges:
        lines.append("### Module dependencies\n\n```mermaid\ngraph LR")
        ids = {}
        for a, b, _ in module_edges[:60]:
            for x in (a, b):
                ids.setdefault(x, f"m{len(ids)}")
            lines.append(f'  {ids[a]}["{a}"] --> {ids[b]}["{b}"]')
        lines.append("```\n")
    if analytics["central_files"]:
        lines.append("### Most central files\n")
        lines += [f"- `{c['file_path']}` — PageRank {c['pagerank']}" for c in analytics["central_files"][:8]]
    if analytics["cycles"]:
        lines.append("\n### Circular imports\n")
        lines += ["- " + " → ".join(f"`{n['file_path']}`" for n in cyc) for cyc in analytics["cycles"][:10]]
    sections["architecture"] = "\n".join(lines) + "\n"

    # modules
    lines = ["## Modules\n"]
    for d in sorted(by_dir):
        fs = by_dir[d]
        code = [f for f in fs if sym_by_file.get(f.path)]
        if not code:
            continue
        lines.append(f"### `{d}`\n")
        for f in code[:40]:
            syms = [s for s in sym_by_file[f.path] if s.kind in {"Function", "Class", "Interface", "DatabaseModel", "ApiEndpoint"} and not s.parent_id]
            doc = ((f.meta or {}).get("extraction") or {}).get("module_doc")
            lines.append(f"- **`{f.path}`** ({f.language}, {f.line_count} lines)" + (f" — {doc.splitlines()[0][:140]}" if doc else ""))
            for s in syms[:12]:
                summary = (s.docstring or "").strip().splitlines()[0][:120] if s.docstring else ""
                lines.append(f"  - `{s.name}` ({s.kind}) — `{_ref(s.file_path, s.start_line)}`" + (f": {summary}" if summary else ""))
        lines.append("")
    sections["modules"] = "\n".join(lines)

    # API
    endpoints = [s for s in symbols if s.kind == "ApiEndpoint"]
    lines = ["## API endpoints\n"]
    if endpoints:
        lines.append("| Method | Route | Handler | Location |\n|---|---|---|---|")
        for e in sorted(endpoints, key=lambda e: ((e.meta or {}).get("route") or "")):
            m = e.meta or {}
            handlers = [g.nodes[u]["name"] for u, _, d in g.in_edges(e.id, data=True) if d["type"] == "HANDLES"] if e.id in g else []
            lines.append(f"| {', '.join(m.get('http_methods') or [])} | `{m.get('route', '')}` | {', '.join(f'`{h}`' for h in handlers) or '—'} | `{_ref(e.file_path, e.start_line)}` |")
    else:
        lines.append("_No HTTP endpoints were detected._")
    sections["api"] = "\n".join(lines) + "\n"

    # database
    models = [s for s in symbols if s.kind in {"DatabaseModel", "DatabaseTable"}]
    lines = ["## Data model\n"]
    for mdl in models:
        lines.append(f"### `{mdl.name}` ({mdl.kind})" + (f" — `{_ref(mdl.file_path, mdl.start_line)}`" if mdl.file_path else ""))
        if mdl.docstring:
            lines.append(mdl.docstring.strip().splitlines()[0])
        if mdl.id in g:
            readers = [(g.nodes[u]["props"].get("qualified_name") or g.nodes[u]["name"], d) for u, _, d in g.in_edges(mdl.id, data=True) if d["type"] == "READS_FROM"]
            writers = [(g.nodes[u]["props"].get("qualified_name") or g.nodes[u]["name"], d) for u, _, d in g.in_edges(mdl.id, data=True) if d["type"] == "WRITES_TO"]
            table = (mdl.meta or {}).get("table")
            if table:
                lines.append(f"- Table: `{table}`")
            if readers:
                lines.append("- Read by: " + ", ".join(f"`{r}` (`{_ref(d.get('file_path'), d.get('line'))}`)" for r, d in readers[:10]))
            if writers:
                lines.append("- Written by: " + ", ".join(f"`{w}` (`{_ref(d.get('file_path'), d.get('line'))}`)" for w, d in writers[:10]))
        lines.append("")
    if not models:
        lines.append("_No database models or tables were detected._")
    sections["database"] = "\n".join(lines) + "\n"

    # dependencies
    ext = []
    for n, d in g.nodes(data=True):
        if d["kind"] == "ExternalDependency":
            importers = {g.nodes[u].get("file_path") for u, _, e in g.in_edges(n, data=True) if e["type"] in {"IMPORTS", "DEPENDS_ON"}}
            ext.append((d["name"], len(importers), sorted(i for i in importers if i)[:3], (d.get("props") or {}).get("ecosystem")))
    ext.sort(key=lambda x: -x[1])
    lines = ["## External dependencies\n", "| Package | Ecosystem | Used by (files) | Examples |", "|---|---|---|---|"]
    lines += [f"| `{n}` | {eco or ''} | {c} | {', '.join(f'`{p}`' for p in ex)} |" for n, c, ex, eco in ext[:80]]
    sections["dependencies"] = "\n".join(lines) + "\n"

    # setup
    lines = ["## Setup (detected files)\n"]
    present = [f for f in SETUP_FILES if (root / f).is_file()]
    nested = [f.path for f in files if f.path.rsplit("/", 1)[-1] in SETUP_FILES and "/" in f.path][:20]
    for f in present + nested:
        lines.append(f"- `{f}`")
    pkg = next((f for f in files if f.path.endswith("package.json")), None)
    if pkg:
        scripts = []
        for s in ((pkg.meta or {}).get("extraction") or {}).get("symbols", []):
            if s.get("kind") == "module":
                scripts = s.get("meta", {}).get("scripts", [])
        if scripts:
            lines.append(f"\n`{pkg.path}` scripts: " + ", ".join(f"`npm run {s}`" for s in scripts))
    env_vars = sorted({d["name"] for n, d in g.nodes(data=True) if d["kind"] == "Variable" and (d.get("props") or {}).get("role") == "env_var"})
    if env_vars:
        lines.append("\n**Environment variables referenced** (names only): " + ", ".join(f"`{v}`" for v in env_vars))
    sections["setup"] = "\n".join(lines) + "\n"

    # symbols reference
    lines = ["## Function & class reference\n"]
    for f in sorted(sym_by_file):
        syms = [s for s in sym_by_file[f] if s.kind in {"Function", "Method", "Class", "Interface", "DatabaseModel"}]
        if not syms:
            continue
        lines.append(f"### `{f}`\n")
        for s in syms[:60]:
            lines.append(f"- **`{s.qualified_name}`** ({s.kind}, `{_ref(s.file_path, s.start_line)}`)")
            if s.signature:
                lines.append(f"  - Signature: `{s.signature[:200]}`")
            if s.docstring:
                lines.append(f"  - {s.docstring.strip().splitlines()[0][:200]}")
        lines.append("")
    sections["symbols"] = "\n".join(lines)
    return {"repository": name, "sections": sections, "order": SECTIONS}


def to_markdown(doc: dict[str, Any], narratives: dict[str, str] | None = None) -> str:
    parts = []
    narratives = narratives or {}
    for key in doc["order"]:
        if key in narratives and narratives[key]:
            parts.append(f"<!-- generated narrative: {key} -->\n{narratives[key].strip()}\n")
        parts.append(doc["sections"].get(key, ""))
    if narratives.get("flows"):
        parts.append("## Execution flows\n\n" + narratives["flows"])
    parts.append("\n---\n_Generated by CodeSense from static analysis of the source code. Narrative sections cite sources as [S#]/[F#] markers from the generation run._\n")
    return "\n\n".join(p for p in parts if p)
