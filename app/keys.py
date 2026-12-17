"""API key creation and signup abuse guards."""
import hashlib
import re
import secrets
import threading
import time
from collections import defaultdict, deque

from sqlalchemy import select

from db import ApiKey, User, utcnow

# Email verification is postponed, so keep a loose syntax check only.
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MAX_EMAIL_LEN = 254
MAX_ACTIVE_KEYS_PER_EMAIL = 5
SIGNUPS_PER_IP_PER_HOUR = 5
SIGNUPS_PER_EMAIL_PER_HOUR = 5


class SignupError(Exception):
    """Refused. `code` is one of: invalid_email, email_exists, too_many_keys,
    rate_limited, invalid_key, last_key, not_found."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def normalize_email(raw):
    email = (raw or "").strip().lower()
    if not email or len(email) > MAX_EMAIL_LEN or not EMAIL_RE.fullmatch(email):
        raise SignupError("invalid_email")
    return email


def generate_key():
    return "egx_" + secrets.token_urlsafe(24)


def hash_key(key):
    return hashlib.sha256(key.encode()).hexdigest()


class SlidingWindowLimiter:
    """In-memory limiter (the app runs a single gunicorn worker)."""

    def __init__(self, limit, window_seconds=3600):
        self.limit = limit
        self.window = window_seconds
        self._hits = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key, now=None):
        now = time.monotonic() if now is None else now
        with self._lock:
            hits = self._hits[key]
            while hits and now - hits[0] >= self.window:
                hits.popleft()
            if len(hits) >= self.limit:
                return False
            hits.append(now)
            return True

    def clear(self):
        with self._lock:
            self._hits.clear()


ip_limiter = SlidingWindowLimiter(SIGNUPS_PER_IP_PER_HOUR)
email_limiter = SlidingWindowLimiter(SIGNUPS_PER_EMAIL_PER_HOUR)
# Wrong-key attempts on the management screen, per client IP.
auth_fail_limiter = SlidingWindowLimiter(20)


def _active_keys(session, user_id):
    return session.scalars(
        select(ApiKey).where(ApiKey.user_id == user_id, ApiKey.revoked_at.is_(None))
    ).all()


def _new_key(session, user_id):
    key = generate_key()
    row = ApiKey(user_id=user_id, key_hash=hash_key(key), prefix=key[:8])
    session.add(row)
    session.flush()
    return key, row


def create_key_for_email(session, raw_email, client_ip):
    """First signup for an email: create the user and the first key. Returns (raw_key, row).

    An email that already exists is refused: without email verification we
    cannot tell the owner from someone else, so extra keys are created from
    the management screen by proving possession of an existing key.
    """
    email = normalize_email(raw_email)
    if not ip_limiter.allow(client_ip) or not email_limiter.allow(email):
        raise SignupError("rate_limited")
    if session.scalar(select(User).where(User.email == email)):
        raise SignupError("email_exists")
    user = User(email=email)
    session.add(user)
    session.flush()
    return _new_key(session, user.id)


def authenticate(session, raw_key, client_ip):
    """Return the active ApiKey for a raw key, or raise SignupError('invalid_key')."""
    raw_key = (raw_key or "").strip()
    found = None
    if raw_key:
        found = session.scalar(
            select(ApiKey).where(ApiKey.key_hash == hash_key(raw_key), ApiKey.revoked_at.is_(None))
        )
    if found is None:
        if not auth_fail_limiter.allow(client_ip):
            raise SignupError("rate_limited")
        raise SignupError("invalid_key")
    return found


def list_keys(session, auth_key):
    return session.scalars(
        select(ApiKey).where(ApiKey.user_id == auth_key.user_id).order_by(ApiKey.id)
    ).all()


def create_additional_key(session, auth_key):
    if len(_active_keys(session, auth_key.user_id)) >= MAX_ACTIVE_KEYS_PER_EMAIL:
        raise SignupError("too_many_keys")
    return _new_key(session, auth_key.user_id)


def revoke_key(session, auth_key, key_id):
    """Revoke one of the caller's own keys. The last active key cannot be revoked
    (the user would be locked out of this screen); create a new one first."""
    target = session.scalar(
        select(ApiKey).where(ApiKey.id == key_id, ApiKey.user_id == auth_key.user_id)
    )
    if target is None:
        raise SignupError("not_found")
    if target.revoked_at is not None:
        return target
    if len(_active_keys(session, auth_key.user_id)) <= 1:
        raise SignupError("last_key")
    target.revoked_at = utcnow()
    return target


def active_key_by_id(session, key_id):
    """The signed-in key (from the session), or None if missing or revoked."""
    if not key_id:
        return None
    return session.scalar(
        select(ApiKey).where(ApiKey.id == key_id, ApiKey.revoked_at.is_(None))
    )
