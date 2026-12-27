from collections.abc import Iterator
from datetime import UTC, datetime

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import get_settings


class Base(DeclarativeBase):
    pass


_url = get_settings().sqlalchemy_url
_is_sqlite = _url.startswith("sqlite")

# pool_pre_ping matters on Neon: idle computes are suspended and drop their connections.
engine = create_engine(
    _url,
    pool_pre_ping=True,
    # Server-side prepared statements do not survive Neon's connection pooler.
    connect_args={"check_same_thread": False, "timeout": 15} if _is_sqlite else {"prepare_threshold": None},
)

if _is_sqlite:

    @event.listens_for(engine, "connect")
    def _enable_foreign_keys(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")


SessionLocal = sessionmaker(engine, expire_on_commit=False)


def get_db() -> Iterator[Session]:
    with SessionLocal() as session:
        yield session


def utcnow() -> datetime:
    return datetime.now(UTC)


def as_utc(value: datetime) -> datetime:
    """SQLite drops the timezone, Postgres keeps it. Normalise both to aware UTC."""
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
