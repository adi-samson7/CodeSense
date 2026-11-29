# Demo Shop

A tiny multi-language shop used to test CodeSense.

- `backend/` — FastAPI app with login, user lookup and registration.
- `frontend/` — React login form calling the backend over `fetch`.
- `services/greeter` — Java greeting service.
- `services/inventory` — Go stock reservation service.

## Authentication

`POST /api/login` calls `AuthService.authenticate`, which looks up the user through
`UserRepository.find_by_username`, verifies the password hash and issues a token with
`create_token`. Protected endpoints call `validate_token`.
