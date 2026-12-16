"""API key creation and signup abuse guards."""
import hashlib
import re
import secrets
import threading
import time
from collections import defaultdict, deque

from sqlalchemy import func, select

from db import ApiKey, User

# Email verification is postponed, so keep a loose syntax check only.
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MAX_EMAIL_LEN = 254
MAX_ACTIVE_KEYS_PER_EMAIL = 3
SIGNUPS_PER_IP_PER_HOUR = 5
SIGNUPS_PER_EMAIL_PER_HOUR = 5


class SignupError(Exception):
    """Signup refused. `code` is one of: invalid_email, too_many_keys, rate_limited."""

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


def create_key_for_email(session, raw_email, client_ip):
    """Create a user (if new) and a new key. Returns the raw key (shown once)."""
    email = normalize_email(raw_email)
    if not ip_limiter.allow(client_ip) or not email_limiter.allow(email):
        raise SignupError("rate_limited")

    user = session.scalar(select(User).where(User.email == email))
    if user is None:
        user = User(email=email)
        session.add(user)
        session.flush()
    else:
        active = session.scalar(
            select(func.count()).select_from(ApiKey).where(
                ApiKey.user_id == user.id, ApiKey.revoked_at.is_(None)
            )
        )
        # Never revoke existing keys on re-signup: without email verification
        # that would let anyone disable another person's key.
        if active >= MAX_ACTIVE_KEYS_PER_EMAIL:
            raise SignupError("too_many_keys")

    key = generate_key()
    session.add(ApiKey(user_id=user.id, key_hash=hash_key(key), prefix=key[:8]))
    return key
