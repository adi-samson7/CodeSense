"""HTTP API for the demo shop."""
from fastapi import FastAPI, HTTPException

from app.database import get_session
from app.repositories.users import UserRepository
from app.services.auth import AuthService, validate_token

app = FastAPI()


@app.post("/api/login")
def login(payload: dict):
    """Authenticate a user and return an access token."""
    service = AuthService(UserRepository(get_session()))
    token = service.authenticate(payload["username"], payload["password"])
    if token is None:
        raise HTTPException(status_code=401, detail="Invalid credentials")
    return {"access_token": token}


@app.get("/api/users/{user_id}")
def get_user(user_id: int, authorization: str):
    """Return a user profile. Requires a valid bearer token."""
    claims = validate_token(authorization.removeprefix("Bearer "))
    repo = UserRepository(get_session())
    user = repo.get_by_id(user_id)
    if user is None or claims is None:
        raise HTTPException(status_code=404)
    return {"id": user.id, "username": user.username}


@app.post("/api/users")
def register(payload: dict):
    """Create a new user account."""
    service = AuthService(UserRepository(get_session()))
    user = service.register(payload["username"], payload["password"])
    return {"id": user.id}
