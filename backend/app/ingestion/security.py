"""Security helpers: path containment, secret-file detection and secret redaction."""
from __future__ import annotations

import re
from pathlib import Path, PurePosixPath

SECRET_FILE_PATTERNS = [
    re.compile(p, re.IGNORECASE)
    for p in [
        r"(^|/)\.env(\..*)?$",
        r"(^|/)\.envrc$",
        r"\.pem$", r"\.key$", r"\.p12$", r"\.pfx$", r"\.jks$", r"\.keystore$", r"\.asc$",
        r"(^|/)id_(rsa|dsa|ecdsa|ed25519)(\.pub)?$",
        r"(^|/)\.npmrc$", r"(^|/)\.pypirc$", r"(^|/)\.netrc$", r"(^|/)\.htpasswd$",
        r"(^|/)credentials(\.json|\.ya?ml)?$",
        r"(^|/)secrets?\.(json|ya?ml|toml)$",
        r"(^|/)service[-_]?account.*\.json$",
        r"\.tfstate(\.backup)?$",
        r"(^|/)\.git-credentials$",
    ]
]
# Allow-list for template files that document env var names without values
SECRET_FILE_ALLOW = re.compile(r"(^|/)\.env\.(example|sample|template|dist)$", re.IGNORECASE)

SECRET_VALUE_PATTERNS = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),  # AWS access key
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b"),  # GitHub tokens
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{40,}\b"),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}\b"),  # OpenAI/Anthropic-style keys
    re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b"),  # Google API key
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b"),  # Slack
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),  # JWT
]
# key = "literal" assignments where the key name looks sensitive
SECRET_ASSIGNMENT = re.compile(
    r"""(?P<key>\b[\w.-]*(?:password|passwd|pwd|secret|api[_-]?key|access[_-]?key|token|private[_-]?key|client[_-]?secret)[\w.-]*\b)"""
    r"""(?P<sep>\s*[:=]\s*|\s*=>\s*)(?P<q>["'])(?P<val>[^"'\n]{4,})(?P=q)""",
    re.IGNORECASE,
)
REDACTED = "«redacted»"


def is_secret_file(rel_path: str) -> bool:
    if SECRET_FILE_ALLOW.search(rel_path):
        return False
    return any(p.search(rel_path) for p in SECRET_FILE_PATTERNS)


def redact_secrets(text: str) -> tuple[str, int]:
    """Replace credential-looking values. Returns (text, number_of_redactions)."""
    count = 0

    def _sub(_m: re.Match) -> str:
        nonlocal count
        count += 1
        return REDACTED

    for pat in SECRET_VALUE_PATTERNS:
        text = pat.sub(_sub, text)

    def _assign(m: re.Match) -> str:
        nonlocal count
        val = m.group("val")
        # keep obvious placeholders / env lookups readable
        if val.startswith(("${", "{{", "<", "process.env", "os.environ")) or val.lower() in {
            "changeme", "your-api-key", "xxx", "none", "null", "true", "false",
        }:
            return m.group(0)
        count += 1
        return f"{m.group('key')}{m.group('sep')}{m.group('q')}{REDACTED}{m.group('q')}"

    text = SECRET_ASSIGNMENT.sub(_assign, text)
    return text, count


def safe_join(root: Path, rel: str) -> Path:
    """Join ``rel`` onto ``root`` and guarantee the result stays inside ``root``."""
    rel_posix = PurePosixPath(rel.replace("\\", "/"))
    if rel_posix.is_absolute() or any(part == ".." for part in rel_posix.parts):
        raise ValueError(f"Unsafe path: {rel}")
    if re.match(r"^[A-Za-z]:", rel):
        raise ValueError(f"Unsafe path: {rel}")
    root_resolved = root.resolve()
    target = (root_resolved / Path(*rel_posix.parts)).resolve() if rel_posix.parts else root_resolved
    if target != root_resolved and root_resolved not in target.parents:
        raise ValueError(f"Path escapes repository root: {rel}")
    return target
