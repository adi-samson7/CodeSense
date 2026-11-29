import io
import stat
import zipfile
from pathlib import Path

import pytest

from app.ingestion import importers
from app.ingestion.scanner import diff_hashes, scan_repository
from app.ingestion.security import is_secret_file, redact_secrets, safe_join
from tests.conftest import copy_sample


def test_scanner_respects_ignore_rules_and_secrets(tmp_path: Path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("def main():\n    return 1\n")
    (tmp_path / ".env").write_text("API_KEY=abc\n")
    (tmp_path / ".env.example").write_text("API_KEY=\n")
    (tmp_path / "id_rsa").write_text("-----BEGIN PRIVATE KEY-----\nx\n-----END PRIVATE KEY-----")
    (tmp_path / "node_modules" / "lib").mkdir(parents=True)
    (tmp_path / "node_modules" / "lib" / "index.js").write_text("module.exports = 1")
    (tmp_path / "build").mkdir()
    (tmp_path / "build" / "out.js").write_text("x")
    (tmp_path / "logo.png").write_bytes(b"\x89PNG\x00\x00")
    (tmp_path / "data.py").write_bytes(b"abc\x00def")  # binary content with code extension
    (tmp_path / "big.py").write_text("x = 1\n" * 50_000)
    (tmp_path / ".gitignore").write_text("generated/\n*.tmp.py\n")
    (tmp_path / "generated").mkdir()
    (tmp_path / "generated" / "g.py").write_text("x = 1")
    (tmp_path / "skip.tmp.py").write_text("x = 1")
    (tmp_path / "bundle.min.js").write_text("var a=1")

    res = scan_repository(tmp_path, max_file_size_kb=64)
    paths = {f.path for f in res.files}
    assert paths == {"src/app.py"}
    assert res.skipped["secret"] >= 2
    assert res.skipped["too_large"] == 1
    assert res.skipped["binary"] >= 2


def test_scanner_custom_excludes(tmp_path: Path):
    (tmp_path / "a.py").write_text("x = 1")
    (tmp_path / "legacy").mkdir()
    (tmp_path / "legacy" / "old.py").write_text("x = 1")
    res = scan_repository(tmp_path, extra_excludes=["legacy/"])
    assert [f.path for f in res.files] == ["a.py"]


def test_empty_repository(tmp_path: Path):
    res = scan_repository(tmp_path)
    assert res.files == []


def test_change_detection():
    cs = diff_hashes({"a": "1", "b": "2", "c": "3"}, {"a": "1", "b": "9", "d": "4"})
    assert cs.added == ["d"] and cs.modified == ["b"] and cs.deleted == ["c"] and cs.unchanged == ["a"]


def test_sample_repo_excludes_env_and_gitignored():
    res = scan_repository(copy_sample("scan_sample"))
    paths = {f.path for f in res.files}
    assert "backend/.env" not in paths
    assert not any(p.startswith("ignored_dir/") for p in paths)
    assert "backend/app/services/auth.py" in paths


@pytest.mark.parametrize("name,expected", [
    (".env", True), ("config/.env.production", True), (".env.example", False), ("keys/server.pem", True),
    ("id_ed25519", True), ("credentials.json", True), ("src/secrets.yaml", True), ("src/app.py", False),
    ("terraform.tfstate", True),
])
def test_secret_file_detection(name, expected):
    assert is_secret_file(name) is expected


def test_redaction_of_credentials():
    text = 'password = "hunter2hunter2"\napi_key: "sk-abcdefghijklmnopqrstuvwx"\ntoken = os.environ["T"]\nAKIAABCDEFGHIJKLMNOP'
    out, n = redact_secrets(text)
    assert "hunter2" not in out and "sk-abcdef" not in out and "AKIAABCDEFGHIJKLMNOP" not in out
    assert 'os.environ["T"]' in out
    assert n >= 3


def test_safe_join_blocks_traversal(tmp_path: Path):
    assert safe_join(tmp_path, "a/b.py") == (tmp_path / "a" / "b.py").resolve()
    for bad in ["../x", "a/../../x", "/etc/passwd", "C:/Windows/x", "..\\x"]:
        with pytest.raises(ValueError):
            safe_join(tmp_path, bad)


def _zip(entries: dict[str, bytes], symlink: str | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
        if symlink:
            info = zipfile.ZipInfo(symlink)
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            zf.writestr(info, "/etc/passwd")
    return buf.getvalue()


def test_zip_extraction_safe(tmp_path: Path):
    z = tmp_path / "ok.zip"
    z.write_bytes(_zip({"proj/a.py": b"x = 1", "proj/sub/b.py": b"y = 2"}))
    root = importers.extract_zip_safely(z, tmp_path / "out")
    assert root.name == "proj" and (root / "sub" / "b.py").read_text() == "y = 2"


def test_zip_slip_rejected(tmp_path: Path):
    z = tmp_path / "slip.zip"
    z.write_bytes(_zip({"../../evil.py": b"x"}))
    with pytest.raises(importers.ImportErrorApp):
        importers.extract_zip_safely(z, tmp_path / "out")
    assert not (tmp_path / "evil.py").exists()


def test_zip_symlink_rejected(tmp_path: Path):
    z = tmp_path / "link.zip"
    z.write_bytes(_zip({"a.py": b"x"}, symlink="link"))
    with pytest.raises(importers.ImportErrorApp):
        importers.extract_zip_safely(z, tmp_path / "out")


def test_zip_bomb_ratio_rejected(tmp_path: Path):
    z = tmp_path / "bomb.zip"
    z.write_bytes(_zip({"big.txt": b"0" * 5_000_000}))
    with pytest.raises(importers.ImportErrorApp, match="compression ratio"):
        importers.extract_zip_safely(z, tmp_path / "out")


def test_not_a_zip(tmp_path: Path):
    z = tmp_path / "x.zip"
    z.write_bytes(b"not a zip")
    with pytest.raises(importers.ImportErrorApp):
        importers.extract_zip_safely(z, tmp_path / "out")


@pytest.mark.parametrize("url,ok", [
    ("https://github.com/owner/repo", True), ("https://github.com/owner/repo.git", True),
    ("http://github.com/owner/repo", False), ("https://gitlab.com/o/r", False),
    ("https://github.com/owner/repo;rm -rf /", False), ("file:///etc", False), ("--upload-pack=x", False),
])
def test_github_url_validation(url, ok):
    if ok:
        assert importers.parse_github_url(url)
    else:
        with pytest.raises(importers.ImportErrorApp):
            importers.parse_github_url(url)


def test_git_env_never_puts_token_in_args():
    env = importers._git_env("ghp_secret")
    joined = " ".join(env[k] for k in env if k.startswith("GIT_CONFIG_VALUE"))
    assert "ghp_secret" not in joined  # token is base64 encoded inside the header
    assert env["GIT_TERMINAL_PROMPT"] == "0"
    assert any(env[k] == "core.hooksPath" for k in env if k.startswith("GIT_CONFIG_KEY"))


def test_local_folder_validation(tmp_path: Path):
    assert importers.validate_local_folder(str(tmp_path)) == tmp_path.resolve()
    with pytest.raises(importers.ImportErrorApp):
        importers.validate_local_folder("relative/path")
    with pytest.raises(importers.ImportErrorApp):
        importers.validate_local_folder(str(tmp_path / "missing"))
