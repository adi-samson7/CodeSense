"""Data access for users."""
from app.models import User


class UserRepository:
    def __init__(self, session):
        self.session = session

    def find_by_username(self, username: str) -> User | None:
        return self.session.query(User).filter_by(username=username).first()

    def get_by_id(self, user_id: int) -> User | None:
        return self.session.query(User).get(user_id)

    def save(self, user: User) -> None:
        self.session.add(user)
        self.session.commit()
