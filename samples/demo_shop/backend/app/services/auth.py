"""Authentication business logic."""
import hashlib

from app.models import User
from app.repositories.users import UserRepository
from app.security.tokens import create_token, decode_token


def hash_password(password: str) -> str:
    return hashlib.sha256(password.encode()).hexdigest()


def validate_token(token: str) -> dict | None:
    """Validate a bearer token and return its claims, or None when invalid."""
    claims = decode_token(token)
    if not claims or "sub" not in claims:
        return None
    return claims


class AuthService:
    """Coordinates credential checks and token issuance."""

    def __init__(self, repo: UserRepository):
        self.repo = repo

    def authenticate(self, username: str, password: str) -> str | None:
        user = self.repo.find_by_username(username)
        if user is None or not self.verify_password(user, password):
            return None
        return create_token(user.id)

    def verify_password(self, user: User, password: str) -> bool:
        return user.password_hash == hash_password(password)

    def register(self, username: str, password: str) -> User:
        user = User(username=username, password_hash=hash_password(password))
        self.repo.save(user)
        return user
