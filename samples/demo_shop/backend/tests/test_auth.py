from app.security.tokens import create_token
from app.services.auth import AuthService, validate_token


class FakeRepo:
    def __init__(self, user=None):
        self.user = user

    def find_by_username(self, username):
        return self.user


def test_validate_token_roundtrip():
    token = create_token(7)
    assert validate_token(token)["sub"] == 7


def test_authenticate_unknown_user():
    service = AuthService(FakeRepo())
    assert service.authenticate("nobody", "pw") is None
