import hashlib
import secrets
import time
from collections import defaultdict, deque
from datetime import timedelta
from typing import Annotated

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import as_utc, get_db, utcnow
from .models import ApiToken, User

SESSION_COOKIE = "twiggy_session"

_hasher = PasswordHasher()
# Checked when an email is unknown, so response time does not reveal which emails exist.
_DUMMY_HASH = _hasher.hash(secrets.token_urlsafe(16))


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerificationError, InvalidHashError):
        return False


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def issue_token(db: Session, user_id: str, kind: str, days: int, label: str = "") -> str:
    """Create a token and return it. This is the only time the plain value exists on the server."""
    token = f"twg_{secrets.token_urlsafe(32)}"
    db.add(
        ApiToken(
            user_id=user_id,
            token_hash=_digest(token),
            kind=kind,
            label=label,
            expires_at=utcnow() + timedelta(days=days),
        )
    )
    return token


def user_for_token(db: Session, token: str) -> User | None:
    row = db.execute(
        select(User, ApiToken).join(ApiToken, ApiToken.user_id == User.id).where(ApiToken.token_hash == _digest(token))
    ).first()
    if not row or as_utc(row.ApiToken.expires_at) <= utcnow():
        return None
    return row.User


def revoke_token(db: Session, token: str) -> None:
    if row := db.scalar(select(ApiToken).where(ApiToken.token_hash == _digest(token))):
        db.delete(row)
        db.commit()


def bearer_token(authorization: str | None) -> str | None:
    scheme, _, value = (authorization or "").partition(" ")
    return value.strip() if scheme.lower() == "bearer" and value.strip() else None


def request_token(request: Request) -> str | None:
    return bearer_token(request.headers.get("authorization")) or request.cookies.get(SESSION_COOKIE)


def current_user(request: Request, db: Annotated[Session, Depends(get_db)]) -> User:
    token = request_token(request)
    user = user_for_token(db, token) if token else None
    if not user:
        raise HTTPException(401, "Log in to continue", headers={"WWW-Authenticate": "Bearer"})
    return user


CurrentUser = Annotated[User, Depends(current_user)]
Db = Annotated[Session, Depends(get_db)]


class RateLimiter:
    """Sliding window held in memory, which is enough for a single instance."""

    def __init__(self, limit: int, window_seconds: int):
        self.limit, self.window = limit, window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str) -> None:
        now = time.monotonic()
        if len(self._hits) > 10_000:
            self._hits = defaultdict(deque, {k: v for k, v in self._hits.items() if v and v[-1] > now - self.window})
        hits = self._hits[key]
        while hits and hits[0] <= now - self.window:
            hits.popleft()
        if len(hits) >= self.limit:
            raise HTTPException(429, "Too many requests. Wait a minute and try again.")
        hits.append(now)


def client_ip(request: Request) -> str:
    # Behind the host's proxy the peer address is the proxy, so the forwarded header is used. It can be
    # spoofed, which is why login attempts are also limited per email.
    forwarded = request.headers.get("x-forwarded-for", "")
    return forwarded.split(",")[0].strip() or (request.client.host if request.client else "unknown")
