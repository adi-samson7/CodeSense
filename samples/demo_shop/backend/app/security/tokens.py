"""Signed token helpers (HMAC based)."""
import base64
import hmac
import json
import os

SECRET = os.getenv("JWT_SECRET", "dev-only")


def _sign(body: bytes) -> str:
    return hmac.new(SECRET.encode(), body, "sha256").hexdigest()


def create_token(user_id: int) -> str:
    body = base64.urlsafe_b64encode(json.dumps({"sub": user_id}).encode())
    return f"{body.decode()}.{_sign(body)}"


def decode_token(token: str) -> dict | None:
    try:
        body, signature = token.rsplit(".", 1)
    except ValueError:
        return None
    if not hmac.compare_digest(_sign(body.encode()), signature):
        return None
    return json.loads(base64.urlsafe_b64decode(body))
