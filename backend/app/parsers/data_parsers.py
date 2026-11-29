"""Light structural extractors for config, markup and docs files."""
from __future__ import annotations

import json
import re

import yaml

from app.parsers.base import CallRef, ExtractedSymbol, FileExtraction, ImportRef

SQL_CREATE = re.compile(r"CREATE\s+(?:OR\s+REPLACE\s+)?(?:TEMP(?:ORARY)?\s+)?(TABLE|VIEW|INDEX|FUNCTION|PROCEDURE|TRIGGER)\s+(?:IF\s+NOT\s+EXISTS\s+)?[`\"\[]?([\w.]+)", re.I)
SQL_REF = re.compile(r"\b(FROM|JOIN|INTO|UPDATE|REFERENCES)\s+[`\"\[]?([A-Za-z_][\w.]*)", re.I)
MD_HEADING = re.compile(r"^(#{1,3})\s+(.+?)\s*#*$")
HTML_SCRIPT = re.compile(r"<script[^>]*\bsrc=[\"']([^\"']+)[\"']", re.I)
HTML_LINK = re.compile(r"<link[^>]*\bhref=[\"']([^\"']+\.css)[\"']", re.I)
HTML_FORM = re.compile(r"<form[^>]*\baction=[\"']([^\"']+)[\"'][^>]*", re.I)
HTML_ID = re.compile(r"\bid=[\"']([\w-]+)[\"']")
CSS_IMPORT = re.compile(r"@import\s+(?:url\()?[\"']([^\"']+)[\"']")
CSS_RULE = re.compile(r"^([^{}@/][^{}]*)\{", re.M)


def _line_of(text: str, index: int) -> int:
    return text.count("\n", 0, index) + 1


def _key_lines(text: str, keys: list[str]) -> dict[str, int]:
    found: dict[str, int] = {}
    for i, line in enumerate(text.splitlines(), 1):
        for k in keys:
            if k not in found and re.match(rf"^\s*[\"']?{re.escape(k)}[\"']?\s*:", line):
                found[k] = i
    return found


def _top_level_config(out: FileExtraction, data, text: str) -> None:
    if not isinstance(data, dict):
        return
    keys = [str(k) for k in data.keys()][:200]
    lines = _key_lines(text, keys)
    total = text.count("\n") + 1
    ordered = sorted(keys, key=lambda k: lines.get(k, total))
    for idx, k in enumerate(ordered):
        start = lines.get(k, 1)
        nxt = [lines.get(o) for o in ordered[idx + 1 :] if lines.get(o)]
        end = (min(nxt) - 1) if nxt else total
        v = data.get(k)
        kind_hint = type(v).__name__
        out.symbols.append(ExtractedSymbol(
            name=k, qualified_name=k, kind="config", start_line=start, end_line=max(start, end),
            signature=f"{k}: {kind_hint}",
        ))


def parse_json(text: str, path: str) -> FileExtraction:
    out = FileExtraction(language="json")
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        out.errors.append(f"Invalid JSON: {exc.msg} (line {exc.lineno})")
        return out
    _top_level_config(out, data, text)
    if path.endswith("package.json") and isinstance(data, dict):
        deps = {**(data.get("dependencies") or {}), **(data.get("devDependencies") or {})}
        for name in deps:
            out.imports.append(ImportRef(module=name, line=_key_lines(text, [name]).get(name, 1)))
        out.symbols.insert(0, ExtractedSymbol(
            name=str(data.get("name") or "package"), qualified_name="package", kind="module",
            start_line=1, end_line=text.count("\n") + 1, docstring=data.get("description"),
            meta={"manifest": "npm", "scripts": list((data.get("scripts") or {}).keys())},
        ))
    return out


def parse_yaml(text: str, path: str) -> FileExtraction:
    out = FileExtraction(language="yaml")
    try:
        docs = list(yaml.safe_load_all(text))
    except yaml.YAMLError as exc:
        out.errors.append(f"Invalid YAML: {exc}")
        return out
    for d in docs[:1]:
        _top_level_config(out, d, text)
    return out


def parse_sql(text: str, path: str) -> FileExtraction:
    out = FileExtraction(language="sql")
    creates = list(SQL_CREATE.finditer(text))
    for i, m in enumerate(creates):
        kind_word, name = m.group(1).upper(), m.group(2)
        start = _line_of(text, m.start())
        end_idx = text.find(";", m.end())
        end = _line_of(text, end_idx) if end_idx != -1 else start
        if kind_word in {"TABLE", "VIEW"}:
            out.symbols.append(ExtractedSymbol(
                name=name, qualified_name=name, kind="table", start_line=start, end_line=end,
                signature=f"CREATE {kind_word} {name}", meta={"sql_kind": kind_word.lower()},
            ))
            out.tables.append((name, "define", start))
        elif kind_word in {"FUNCTION", "PROCEDURE", "TRIGGER"}:
            out.symbols.append(ExtractedSymbol(
                name=name, qualified_name=name, kind="function", start_line=start, end_line=end,
                signature=f"CREATE {kind_word} {name}",
            ))
    for m in SQL_REF.finditer(text):
        kw, table = m.group(1).upper(), m.group(2)
        op = "read" if kw in {"FROM", "JOIN", "REFERENCES"} else "write"
        out.tables.append((table, op, _line_of(text, m.start())))
    return out


def parse_markdown(text: str, path: str) -> FileExtraction:
    out = FileExtraction(language="markdown")
    lines = text.splitlines()
    heads = [(i + 1, len(m.group(1)), m.group(2)) for i, l in enumerate(lines) if (m := MD_HEADING.match(l))]
    for idx, (ln, level, title) in enumerate(heads):
        end = heads[idx + 1][0] - 1 if idx + 1 < len(heads) else len(lines)
        out.symbols.append(ExtractedSymbol(
            name=title[:200], qualified_name=title[:200], kind="doc_section", start_line=ln,
            end_line=max(ln, end), meta={"level": level},
        ))
    if lines and not heads:
        out.symbols.append(ExtractedSymbol(name=path.rsplit("/", 1)[-1], qualified_name="doc", kind="doc_section",
                                           start_line=1, end_line=len(lines)))
    return out


def parse_html(text: str, path: str) -> FileExtraction:
    out = FileExtraction(language="html")
    for m in HTML_SCRIPT.finditer(text):
        out.imports.append(ImportRef(module=m.group(1), line=_line_of(text, m.start())))
    for m in HTML_LINK.finditer(text):
        out.imports.append(ImportRef(module=m.group(1), line=_line_of(text, m.start())))
    for m in HTML_FORM.finditer(text):
        ln = _line_of(text, m.start())
        out.calls.append(CallRef(caller=None, callee=f"http:{m.group(1)}", line=ln))
        out.symbols.append(ExtractedSymbol(name=f"form → {m.group(1)}", qualified_name=f"form:{m.group(1)}:{ln}",
                                           kind="config", start_line=ln, end_line=ln, meta={"form_action": m.group(1)}))
    return out


def parse_css(text: str, path: str) -> FileExtraction:
    out = FileExtraction(language="css")
    for m in CSS_IMPORT.finditer(text):
        out.imports.append(ImportRef(module=m.group(1), line=_line_of(text, m.start())))
    return out


def parse_toml(text: str, path: str) -> FileExtraction:
    out = FileExtraction(language="toml")
    for i, line in enumerate(text.splitlines(), 1):
        m = re.match(r"^\s*\[+([^\]]+)\]+\s*$", line)
        if m:
            out.symbols.append(ExtractedSymbol(name=m.group(1), qualified_name=m.group(1), kind="config",
                                               start_line=i, end_line=i))
    return out


DATA_PARSERS = {
    "json": parse_json, "yaml": parse_yaml, "sql": parse_sql, "markdown": parse_markdown,
    "html": parse_html, "css": parse_css, "toml": parse_toml,
}
