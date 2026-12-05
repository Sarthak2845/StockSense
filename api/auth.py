import os
from datetime import datetime, timedelta, timezone

import bcrypt
import jwt
from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from psycopg import Connection
from pydantic import BaseModel, Field, SecretStr

from db import get_conn

router = APIRouter(prefix="/auth", tags=["auth"])
bearer = HTTPBearer(auto_error=False)
ROLES = {"owner", "staff"}
DUMMY_HASH = bcrypt.hashpw(b"invalid login", bcrypt.gensalt())


def seed_users(pool):
    for role in sorted(ROLES):
        username = os.getenv(f"DASHBOARD_{role.upper()}_USER", role).strip()
        password = os.getenv(f"DASHBOARD_{role.upper()}_PASSWORD")
        if not password:
            continue
        if not username or len(username) > 100 or not 12 <= len(password.encode()) <= 72:
            raise ValueError(f"Invalid dashboard credentials for {role}")
        with pool.connection() as conn:
            existing = conn.execute(
                "SELECT username, password_hash FROM dashboard_users WHERE role = %s", (role,)
            ).fetchone()
            if existing and existing["username"] == username and bcrypt.checkpw(
                password.encode(), existing["password_hash"].encode()
            ):
                continue
            hashed = bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()
            conn.execute(
                """INSERT INTO dashboard_users (username, password_hash, role) VALUES (%s, %s, %s)
                   ON CONFLICT (role) DO UPDATE SET username = EXCLUDED.username,
                   password_hash = EXCLUDED.password_hash""",
                (username, hashed, role),
            )


def token_claims(token: str) -> dict:
    secret = os.getenv("JWT_SECRET")
    if not secret:
        raise HTTPException(503, "authentication unavailable")
    try:
        claims = jwt.decode(token, secret, algorithms=["HS256"], options={"require": ["exp", "sub"]})
    except jwt.PyJWTError as exc:
        raise HTTPException(401, "invalid or expired token") from exc
    if claims.get("role") not in ("owner", "staff"):
        raise HTTPException(403, "role forbidden")
    return claims


def require_user(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)) -> dict:
    if not credentials:
        raise HTTPException(401, "bearer token required", headers={"WWW-Authenticate": "Bearer"})
    return token_claims(credentials.credentials)


def require_owner(user: dict = Depends(require_user)) -> dict:
    if user["role"] != "owner":
        raise HTTPException(403, "owner role required")
    return user


class Login(BaseModel):
    username: str = Field(min_length=1, max_length=100)
    password: SecretStr = Field(min_length=1, max_length=72)


@router.post("/login")
def login(body: Login, conn: Connection = Depends(get_conn)) -> dict:
    secret = os.getenv("JWT_SECRET")
    if not secret:
        raise HTTPException(503, "authentication unavailable")
    row = conn.execute(
        "SELECT username, password_hash, role FROM dashboard_users WHERE username = %s",
        (body.username,),
    ).fetchone()
    password = body.password.get_secret_value().encode()
    hashed = row["password_hash"].encode() if row else DUMMY_HASH
    if len(password) > 72 or not bcrypt.checkpw(password, hashed) or not row:
        raise HTTPException(401, "invalid credentials")
    expires = datetime.now(timezone.utc) + timedelta(hours=1)
    token = jwt.encode({"sub": row["username"], "role": row["role"], "exp": expires}, secret, algorithm="HS256")
    return {"access_token": token, "token_type": "bearer", "role": row["role"]}
