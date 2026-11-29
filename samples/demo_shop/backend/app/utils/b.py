from app.utils import a


def pong(n: int) -> int:
    return a.ping(n - 1) if n > 0 else 0
