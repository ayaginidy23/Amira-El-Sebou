"""
Login, password hashing, signed tokens and role checks.

- Passwords: PBKDF2-HMAC-SHA256, 200,000 iterations, random salt (Python standard library).
- Tokens: payload + HMAC-SHA256 signature, valid 8 hours. The secret lives in
  backend/.app_secret (created once, never committed) or the APP_SECRET variable.
- Roles: viewer < manager < admin. Each endpoint asks for a minimum role.
- Brute force: 5 wrong passwords for one username -> locked for 60 seconds.
- The login query runs as `app_auth`, which can only read users and set last_login_at.
"""
import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path

from fastapi import Depends, HTTPException, Request
from sqlalchemy import create_engine, text

AUTH_DB_URL = os.environ.get(
    "AUTH_DATABASE_URL", "postgresql+psycopg2://app_auth:app_auth_pw@localhost:4357/project4"
)
ENGINE = create_engine(AUTH_DB_URL, pool_pre_ping=True)

ITERATIONS = 200_000
TOKEN_HOURS = 8
ROLE_LEVEL = {"viewer": 1, "manager": 2, "admin": 3}
MAX_FAILS, LOCK_SECONDS = 5, 60
SECRET_FILE = Path(__file__).with_name(".app_secret")


def _load_secret() -> bytes:
    if os.environ.get("APP_SECRET"):
        return os.environ["APP_SECRET"].encode()
    if not SECRET_FILE.exists():
        SECRET_FILE.write_text(secrets.token_hex(32))
    return SECRET_FILE.read_text().strip().encode()


SECRET = _load_secret()


# ------------------------------------------------------------------
# Passwords
# ------------------------------------------------------------------
def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, ITERATIONS)
    return f"pbkdf2_sha256${ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _algo, iterations, salt, expected = stored.split("$")
    except (ValueError, AttributeError):
        return False
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(iterations))
    return hmac.compare_digest(digest.hex(), expected)


DUMMY_HASH = hash_password(secrets.token_hex(8))  # same work when the user does not exist


# ------------------------------------------------------------------
# Tokens
# ------------------------------------------------------------------
def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _unb64(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _sign(body: str) -> str:
    return _b64(hmac.new(SECRET, body.encode(), hashlib.sha256).digest())


def make_token(user: dict) -> str:
    payload = {"u": user["username"], "r": user["role"], "n": user.get("display_name"),
               "exp": int(time.time()) + TOKEN_HOURS * 3600}
    body = _b64(json.dumps(payload).encode())
    return f"{body}.{_sign(body)}"


def read_token(token: str) -> dict | None:
    try:
        body, signature = token.split(".")
        if not hmac.compare_digest(signature, _sign(body)):
            return None
        payload = json.loads(_unb64(body))
    except (ValueError, TypeError):
        return None
    return payload if payload.get("exp", 0) > time.time() else None


# ------------------------------------------------------------------
# Login
# ------------------------------------------------------------------
_failures: dict[str, list[float]] = {}


def login(username: str, password: str) -> dict:
    username = (username or "").strip().lower()
    now = time.time()
    recent = [t for t in _failures.get(username, []) if now - t < LOCK_SECONDS]
    if len(recent) >= MAX_FAILS:
        raise HTTPException(status_code=429, detail="too many attempts, wait a minute")

    with ENGINE.connect() as conn:
        row = conn.execute(
            text("""select username, display_name, password_hash, role
                    from app.users where username = :u and is_active"""),
            {"u": username},
        ).mappings().first()

    ok = verify_password(password or "", row["password_hash"] if row else DUMMY_HASH) and row is not None
    if not ok:
        _failures[username] = recent + [now]
        raise HTTPException(status_code=401, detail="wrong username or password")

    _failures.pop(username, None)
    with ENGINE.begin() as conn:
        conn.execute(text("update app.users set last_login_at = now() where username = :u"), {"u": username})
    user = {"username": row["username"], "display_name": row["display_name"], "role": row["role"]}
    return {"token": make_token(user), "user": user}


# ------------------------------------------------------------------
# FastAPI dependencies
# ------------------------------------------------------------------
def current_user(request: Request) -> dict:
    header = request.headers.get("authorization", "")
    token = header[7:] if header.lower().startswith("bearer ") else ""
    payload = read_token(token) if token else None
    if not payload:
        raise HTTPException(status_code=401, detail="please log in")
    return {"username": payload["u"], "role": payload["r"], "display_name": payload.get("n")}


def require(min_role: str):
    """Depends(require('manager')) -> 403 for roles below manager."""
    def check(user: dict = Depends(current_user)) -> dict:
        if ROLE_LEVEL.get(user["role"], 0) < ROLE_LEVEL[min_role]:
            raise HTTPException(status_code=403, detail=f"this needs the {min_role} role")
        return user
    return check
