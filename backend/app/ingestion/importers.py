"""Repository importers: local folder, ZIP archive and GitHub.

Security notes
- ZIP extraction validates every member path, rejects symlinks, limits entry count, total
  uncompressed size and compression ratio (zip bombs).
- Git operations never run repository code: hooks are disabled, submodules are not fetched,
  only https://github.com URLs are accepted, and the access token is passed through
  environment-scoped git config (never written into the remote URL or .git/config).
"""
from __future__ import annotations

import base64
import os
import re
import shutil
import stat
import subprocess
import zipfile
from pathlib import Path

from app.core.config import get_settings
from app.core.errors import AppError
from app.ingestion.security import safe_join

GITHUB_URL = re.compile(r"^https://github\.com/(?P<owner>[A-Za-z0-9_.-]+)/(?P<repo>[A-Za-z0-9_.-]+?)(?:\.git)?/?$")
BRANCH_NAME = re.compile(r"^[A-Za-z0-9._/-]{1,200}$")


class ImportErrorApp(AppError):
    code = "import_failed"


# ---------------------------------------------------------------- local

def validate_local_folder(path_str: str) -> Path:
    if not path_str or "\x00" in path_str:
        raise ImportErrorApp("A folder path is required")
    path = Path(path_str).expanduser()
    if not path.is_absolute():
        raise ImportErrorApp("Please provide an absolute folder path")
    try:
        path = path.resolve(strict=True)
    except (OSError, RuntimeError):
        raise ImportErrorApp(f"Folder does not exist: {path_str}")
    if not path.is_dir():
        raise ImportErrorApp(f"Not a directory: {path_str}")
    settings = get_settings()
    if settings.allowed_local_roots:
        roots = [Path(r).resolve() for r in settings.allowed_local_roots]
        if not any(path == r or r in path.parents for r in roots):
            raise ImportErrorApp(
                "Folder is outside the allowed roots (CODESENSE_ALLOWED_LOCAL_ROOTS)", status_code=403
            )
    data_dir = settings.data_dir.resolve()
    if path == data_dir or data_dir in path.parents:
        raise ImportErrorApp("Cannot import CodeSense's own data directory")
    if not os.access(path, os.R_OK):
        raise ImportErrorApp("Folder is not readable", status_code=403)
    return path


# ---------------------------------------------------------------- zip

def extract_zip_safely(zip_path: Path, dest: Path) -> Path:
    settings = get_settings()
    max_total = settings.max_zip_size_mb * 1024 * 1024 * 5  # uncompressed budget
    max_entries = settings.max_zip_entries
    dest.mkdir(parents=True, exist_ok=True)
    try:
        zf = zipfile.ZipFile(zip_path)
    except zipfile.BadZipFile:
        raise ImportErrorApp("The uploaded file is not a valid ZIP archive")
    with zf:
        infos = zf.infolist()
        if len(infos) > max_entries:
            raise ImportErrorApp(f"ZIP has too many entries ({len(infos)} > {max_entries})")
        total = 0
        for info in infos:
            mode = (info.external_attr >> 16) & 0xFFFF
            if stat.S_ISLNK(mode):
                raise ImportErrorApp(f"ZIP contains a symbolic link, refusing: {info.filename}")
            if info.flag_bits & 0x1:
                raise ImportErrorApp("Encrypted ZIP archives are not supported")
            total += info.file_size
            if total > max_total:
                raise ImportErrorApp("ZIP uncompressed size exceeds the configured limit")
            if info.compress_size and info.file_size / max(info.compress_size, 1) > 200:
                raise ImportErrorApp(f"Suspicious compression ratio for {info.filename}")
            try:
                safe_join(dest, info.filename)
            except ValueError as exc:
                raise ImportErrorApp(str(exc))
        for info in infos:
            target = safe_join(dest, info.filename)
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, target.open("wb") as out:
                shutil.copyfileobj(src, out, 1024 * 1024)
    # If the archive wraps everything in a single top-level folder, use it as the root.
    children = [c for c in dest.iterdir() if c.name != "__MACOSX"]
    if len(children) == 1 and children[0].is_dir():
        return children[0]
    return dest


# ---------------------------------------------------------------- github

def parse_github_url(url: str) -> tuple[str, str]:
    m = GITHUB_URL.match(url.strip())
    if not m:
        raise ImportErrorApp("Only https://github.com/<owner>/<repo> URLs are supported")
    return m.group("owner"), m.group("repo")


def _git_env(token: str | None) -> dict[str, str]:
    env = {
        **os.environ,
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_ASKPASS": "echo",
        "GIT_LFS_SKIP_SMUDGE": "1",
    }
    pairs = [
        ("core.hooksPath", os.devnull),
        ("protocol.file.allow", "never"),
        ("protocol.ext.allow", "never"),
        ("submodule.recurse", "false"),
        ("core.symlinks", "false"),
    ]
    if token:
        basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        pairs.append(("http.https://github.com/.extraheader", f"AUTHORIZATION: basic {basic}"))
    env["GIT_CONFIG_COUNT"] = str(len(pairs))
    for i, (k, v) in enumerate(pairs):
        env[f"GIT_CONFIG_KEY_{i}"] = k
        env[f"GIT_CONFIG_VALUE_{i}"] = v
    return env


def _run_git(args: list[str], token: str | None, cwd: Path | None = None, timeout: int = 600) -> str:
    if shutil.which("git") is None:
        raise ImportErrorApp("git is not installed on the server", status_code=503)
    try:
        proc = subprocess.run(
            ["git", *args], cwd=cwd, env=_git_env(token), capture_output=True, text=True,
            timeout=timeout, check=False,
        )
    except subprocess.TimeoutExpired:
        raise ImportErrorApp("git operation timed out")
    if proc.returncode != 0:
        msg = (proc.stderr or proc.stdout).strip().splitlines()
        detail = msg[-1] if msg else "unknown error"
        if token:
            detail = detail.replace(token, "***")
        if "Authentication failed" in detail or "could not read Username" in detail or "not found" in detail:
            detail += " (is the repository private? provide a personal access token)"
        raise ImportErrorApp(f"git failed: {detail}")
    return proc.stdout


def list_remote_branches(url: str, token: str | None = None) -> tuple[list[str], str | None]:
    parse_github_url(url)
    out = _run_git(["ls-remote", "--symref", url, "HEAD", "refs/heads/*"], token, timeout=60)
    branches, default = [], None
    for line in out.splitlines():
        if line.startswith("ref: refs/heads/") and line.endswith("\tHEAD"):
            default = line[len("ref: refs/heads/") : -len("\tHEAD")]
        elif "\trefs/heads/" in line:
            branches.append(line.split("\trefs/heads/", 1)[1])
    return sorted(branches), default


def clone_github(url: str, dest: Path, branch: str | None, token: str | None) -> None:
    parse_github_url(url)
    if branch and not BRANCH_NAME.match(branch):
        raise ImportErrorApp("Invalid branch name")
    if dest.exists():
        shutil.rmtree(dest, onexc=_force_remove)
    dest.parent.mkdir(parents=True, exist_ok=True)
    args = ["clone", "--depth", "1", "--single-branch", "--no-tags"]
    if branch:
        args += ["--branch", branch]
    args += ["--", url, str(dest)]
    _run_git(args, token)


def update_github(dest: Path, branch: str, token: str | None) -> None:
    if not BRANCH_NAME.match(branch):
        raise ImportErrorApp("Invalid branch name")
    _run_git(["fetch", "--depth", "1", "origin", branch], token, cwd=dest)
    _run_git(["reset", "--hard", "FETCH_HEAD"], token, cwd=dest)
    _run_git(["clean", "-fdx"], token, cwd=dest)


def current_branch(dest: Path) -> str | None:
    try:
        return _run_git(["rev-parse", "--abbrev-ref", "HEAD"], None, cwd=dest, timeout=30).strip()
    except AppError:
        return None


def _force_remove(func, path, _exc):  # pragma: no cover - windows read-only .git files
    os.chmod(path, stat.S_IWRITE)
    func(path)


def remove_tree(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path, onexc=_force_remove)
