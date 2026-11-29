"""Repository scanner: walks a directory, applies ignore rules and hashes files.

Never follows symlinks (a malicious repo could link to files outside its root) and never
reads files that look like secrets.
"""
from __future__ import annotations

import hashlib
import os
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import pathspec

from app.ingestion.languages import detect_language
from app.ingestion.security import is_secret_file

DEFAULT_EXCLUDED_DIRS = {
    ".git", ".hg", ".svn", "node_modules", "bower_components", "vendor", "__pycache__",
    ".venv", "venv", "env", ".env", ".tox", ".nox", ".mypy_cache", ".pytest_cache", ".ruff_cache",
    "dist", "build", "out", "target", "bin", "obj", ".next", ".nuxt", ".svelte-kit", ".turbo",
    ".cache", "coverage", "htmlcov", ".idea", ".vscode", ".gradle", "Pods", ".terraform",
    "site-packages", ".parcel-cache", ".angular", "storybook-static",
}
DEFAULT_EXCLUDED_GLOBS = [
    "*.min.js", "*.min.css", "*.map", "*.lock", "package-lock.json", "yarn.lock", "pnpm-lock.yaml",
    "poetry.lock", "Cargo.lock", "composer.lock", "Gemfile.lock", "*.pb.go", "*_pb2.py",
    "*.generated.*", "*.g.dart", "*.designer.cs",
]
BINARY_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".ico", ".webp", ".svgz", ".pdf", ".zip", ".gz",
    ".tar", ".tgz", ".7z", ".rar", ".jar", ".war", ".class", ".exe", ".dll", ".so", ".dylib",
    ".o", ".a", ".lib", ".pyc", ".pyo", ".whl", ".woff", ".woff2", ".ttf", ".otf", ".eot",
    ".mp3", ".mp4", ".mov", ".avi", ".wav", ".flac", ".ogg", ".webm", ".db", ".sqlite",
    ".sqlite3", ".bin", ".dat", ".parquet", ".npy", ".pkl", ".pt", ".onnx", ".h5", ".psd",
}


@dataclass
class ScannedFile:
    path: str  # posix, relative to root
    abs_path: Path
    language: str | None
    size: int
    sha256: str


@dataclass
class ScanResult:
    files: list[ScannedFile] = field(default_factory=list)
    skipped: Counter = field(default_factory=Counter)
    directories: list[str] = field(default_factory=list)


def _is_binary(path: Path) -> bool:
    try:
        with path.open("rb") as fh:
            chunk = fh.read(8192)
    except OSError:
        return True
    if b"\x00" in chunk:
        return True
    return False


def hash_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(65536), b""):
            h.update(block)
    return h.hexdigest()


class _GitIgnore:
    """Hierarchical .gitignore matcher (each file applies relative to its directory)."""

    def __init__(self) -> None:
        self._specs: list[tuple[str, pathspec.PathSpec]] = []

    def add(self, rel_dir: str, gitignore: Path) -> None:
        try:
            lines = gitignore.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            return
        spec = pathspec.PathSpec.from_lines("gitignore", lines)
        self._specs.append((rel_dir, spec))

    def ignored(self, rel_path: str, is_dir: bool = False) -> bool:
        for base, spec in self._specs:
            if base and not (rel_path == base or rel_path.startswith(base + "/")):
                continue
            sub = rel_path[len(base) + 1 :] if base else rel_path
            if spec.match_file(sub + ("/" if is_dir else "")):
                return True
        return False


def scan_repository(
    root: Path,
    *,
    max_file_size_kb: int = 512,
    extra_excludes: list[str] | None = None,
    respect_gitignore: bool = True,
) -> ScanResult:
    root = root.resolve()
    result = ScanResult()
    custom = pathspec.PathSpec.from_lines("gitignore", DEFAULT_EXCLUDED_GLOBS + (extra_excludes or []))
    gitignore = _GitIgnore()
    max_bytes = max_file_size_kb * 1024

    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        current = Path(dirpath)
        rel_dir = current.relative_to(root).as_posix()
        rel_dir = "" if rel_dir == "." else rel_dir
        if respect_gitignore and (current / ".gitignore").is_file():
            gitignore.add(rel_dir, current / ".gitignore")

        keep = []
        for d in sorted(dirnames):
            rel = f"{rel_dir}/{d}" if rel_dir else d
            full = current / d
            if full.is_symlink():
                result.skipped["symlink"] += 1
            elif d in DEFAULT_EXCLUDED_DIRS or (d.startswith(".") and d not in {".github"}):
                result.skipped["excluded_dir"] += 1
            elif custom.match_file(rel + "/") or (respect_gitignore and gitignore.ignored(rel, True)):
                result.skipped["ignored"] += 1
            else:
                keep.append(d)
                result.directories.append(rel)
        dirnames[:] = keep

        for name in sorted(filenames):
            rel = f"{rel_dir}/{name}" if rel_dir else name
            full = current / name
            if full.is_symlink():
                result.skipped["symlink"] += 1
                continue
            if is_secret_file(rel):
                result.skipped["secret"] += 1
                continue
            if name == ".gitignore":
                continue
            if custom.match_file(rel) or (respect_gitignore and gitignore.ignored(rel)):
                result.skipped["ignored"] += 1
                continue
            if full.suffix.lower() in BINARY_EXTENSIONS:
                result.skipped["binary"] += 1
                continue
            language = detect_language(rel)
            if language is None:
                result.skipped["unsupported"] += 1
                continue
            try:
                size = full.stat().st_size
            except OSError:
                result.skipped["unreadable"] += 1
                continue
            if size > max_bytes:
                result.skipped["too_large"] += 1
                continue
            if _is_binary(full):
                result.skipped["binary"] += 1
                continue
            result.files.append(
                ScannedFile(path=rel, abs_path=full, language=language, size=size, sha256=hash_file(full))
            )
    return result


@dataclass
class ChangeSet:
    added: list[str] = field(default_factory=list)
    modified: list[str] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)

    @property
    def changed(self) -> list[str]:
        return self.added + self.modified

    def as_dict(self) -> dict[str, int]:
        return {k: len(getattr(self, k)) for k in ("added", "modified", "deleted", "unchanged")}


def diff_hashes(previous: dict[str, str], current: dict[str, str]) -> ChangeSet:
    cs = ChangeSet()
    for path, sha in current.items():
        old = previous.get(path)
        if old is None:
            cs.added.append(path)
        elif old != sha:
            cs.modified.append(path)
        else:
            cs.unchanged.append(path)
    cs.deleted = [p for p in previous if p not in current]
    return cs
