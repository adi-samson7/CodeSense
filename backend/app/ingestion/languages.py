"""File extension → language mapping."""
from __future__ import annotations

from pathlib import PurePosixPath

EXTENSION_LANGUAGES: dict[str, str] = {
    ".py": "python", ".pyi": "python",
    ".js": "javascript", ".jsx": "javascript", ".mjs": "javascript", ".cjs": "javascript",
    ".ts": "typescript", ".mts": "typescript", ".cts": "typescript",
    ".tsx": "tsx",
    ".java": "java",
    ".c": "c", ".h": "c",
    ".cc": "cpp", ".cpp": "cpp", ".cxx": "cpp", ".hpp": "cpp", ".hh": "cpp", ".hxx": "cpp",
    ".cs": "csharp",
    ".go": "go",
    ".rs": "rust",
    ".php": "php",
    ".rb": "ruby",
    ".html": "html", ".htm": "html",
    ".css": "css", ".scss": "css",
    ".json": "json",
    ".yaml": "yaml", ".yml": "yaml",
    ".sql": "sql",
    ".md": "markdown",
    ".toml": "toml",
}

# Languages whose structure we extract (definitions/imports/calls)
CODE_LANGUAGES = {
    "python", "javascript", "typescript", "tsx", "java", "c", "cpp", "csharp", "go", "rust",
    "php", "ruby",
}
# Languages indexed as structured config / markup / docs
DATA_LANGUAGES = {"html", "css", "json", "yaml", "sql", "markdown", "toml"}

DISPLAY_NAMES = {
    "python": "Python", "javascript": "JavaScript", "typescript": "TypeScript", "tsx": "TypeScript",
    "java": "Java", "c": "C", "cpp": "C++", "csharp": "C#", "go": "Go", "rust": "Rust",
    "php": "PHP", "ruby": "Ruby", "html": "HTML", "css": "CSS", "json": "JSON", "yaml": "YAML",
    "sql": "SQL", "markdown": "Markdown", "toml": "TOML",
}

SPECIAL_FILENAMES = {"dockerfile": "dockerfile", "makefile": "makefile"}


def detect_language(path: str) -> str | None:
    p = PurePosixPath(path)
    lang = EXTENSION_LANGUAGES.get(p.suffix.lower())
    if lang:
        return lang
    return SPECIAL_FILENAMES.get(p.name.lower())


def display_language(lang: str | None) -> str:
    return DISPLAY_NAMES.get(lang or "", lang or "Other")
