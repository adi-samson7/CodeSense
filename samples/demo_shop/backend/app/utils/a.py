from app.utils import b


def ping(n: int) -> int:
    return b.pong(n - 1) if n > 0 else 0
