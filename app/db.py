"""Database access for API keys (PostgreSQL in production, SQLite in tests).

The public price endpoints never depend on the database: when DATABASE_URL is
not set, or the database is unreachable, only signup is unavailable.
"""
import os
import threading
from typing import Optional
from contextlib import contextmanager
from datetime import date, datetime, timezone

from sqlalchemy import Date, DateTime, ForeignKey, Integer, String, create_engine
from sqlalchemy.orm import (
    DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker,
)
from sqlalchemy.pool import StaticPool


def utcnow():
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # Email verification is postponed; stays NULL until it is built.
    verified_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    keys: Mapped[list["ApiKey"]] = relationship(back_populates="user")


class ApiKey(Base):
    __tablename__ = "api_keys"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    # Only a SHA-256 hash of the key is stored; the key is shown once.
    key_hash: Mapped[str] = mapped_column(String(64), unique=True)
    prefix: Mapped[str] = mapped_column(String(12))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    user: Mapped[User] = relationship(back_populates="keys")


class ApiKeyUsage(Base):
    """Requests per API key per UTC day (written in batches)."""

    __tablename__ = "api_key_usage"

    key_id: Mapped[int] = mapped_column(ForeignKey("api_keys.id"), primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    requests: Mapped[int] = mapped_column(Integer, default=0)


_lock = threading.Lock()
_engine = None
_sessionmaker = None


def _normalize_url(url):
    # Hosting providers often hand out postgres:// or postgresql://; use psycopg 3.
    for old in ("postgres://", "postgresql://"):
        if url.startswith(old):
            return "postgresql+psycopg://" + url[len(old):]
    return url


def init_db(url=None):
    """Connect and create tables. Returns True when the database is ready."""
    global _engine, _sessionmaker
    url = url or os.environ.get("DATABASE_URL")
    if not url:
        return False
    url = _normalize_url(url)
    if url.startswith("sqlite"):
        kwargs = {"connect_args": {"check_same_thread": False}, "poolclass": StaticPool}
    else:
        kwargs = {"pool_pre_ping": True, "connect_args": {"connect_timeout": 3}}
    engine = create_engine(url, **kwargs)
    Base.metadata.create_all(engine)
    with _lock:
        _engine = engine
        _sessionmaker = sessionmaker(engine, expire_on_commit=False)
    return True


def reset_db():
    """Forget the connection (used by tests)."""
    global _engine, _sessionmaker
    with _lock:
        if _engine is not None:
            _engine.dispose()
        _engine = _sessionmaker = None


def _configured():
    """True when a database is configured (cheap; does not connect)."""
    return _sessionmaker is not None or bool(os.environ.get("DATABASE_URL"))


def ensure_ready():
    """True if the database is usable; tries to connect if not yet connected."""
    if _sessionmaker is not None:
        return True
    try:
        return init_db()
    except Exception:
        return False


@contextmanager
def session_scope():
    session = _sessionmaker()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
