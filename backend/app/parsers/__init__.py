"""Parser dispatch: choose the best extractor for a language. Never raises."""
from __future__ import annotations

import logging

from app.parsers.base import FileExtraction
from app.parsers.data_parsers import DATA_PARSERS
from app.parsers.python_parser import parse_python

log = logging.getLogger(__name__)


def parse_file(source: str, path: str, language: str | None) -> FileExtraction:
    lang = language or "unknown"
    try:
        if lang == "python":
            return parse_python(source, path)
        if lang in DATA_PARSERS:
            return DATA_PARSERS[lang](source, path)
        from app.parsers import treesitter_parser as ts

        if ts.available(lang):
            return ts.parse_with_treesitter(source, path, lang)
        out = FileExtraction(language=lang)
        out.errors.append(f"No structural parser for {lang}; indexed as plain text")
        return out
    except Exception as exc:  # malformed input must never crash ingestion
        log.exception("Parser failed for %s", path)
        out = FileExtraction(language=lang)
        out.errors.append(f"Parser error: {type(exc).__name__}: {exc}")
        return out
