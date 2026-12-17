"""Accounts (email + password) and API keys, with abuse guards."""
import hashlib
import hmac
import re
import secrets
import threading
import time
from collections import deque
from datetime import datetime, timezone

from sqlalchemy import select
from werkzeug.security import check_password_hash, generate_password_hash

from db import ApiKey, ApiKeyUsage, User, utcnow

# Email verification is postponed, so keep a loose syntax check only.
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MAX_EMAIL_LEN = 254
MIN_PASSWORD_LEN = 8
MAX_PASSWORD_LEN = 128  # bounds the cost of hashing
MAX_ACTIVE_KEYS_PER_USER = 5
SIGNUPS_PER_IP_PER_HOUR = 5
SIGNUPS_PER_EMAIL_PER_HOUR = 5
FAILED_LOGINS_PER_IP_PER_HOUR = 30
FAILED_LOGINS_PER_EMAIL_IP_PER_HOUR = 5
# pbkdf2 works on every Python build (hashlib.scrypt is missing on some).
PASSWORD_HASH_METHOD = "pbkdf2:sha256:600000"


class AccountError(Exception):
    """Refused. `code` is one of: invalid_email, weak_password, password_mismatch,
    email_exists, invalid_credentials, rate_limited, too_many_keys, not_found."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def normalize_email(raw):
    email = (raw or "").strip().lower()
    if not email or len(email) > MAX_EMAIL_LEN or not EMAIL_RE.fullmatch(email):
        raise AccountError("invalid_email")
    return email


def check_new_password(password, confirm, email):
    password = password or ""
    if len(password) < MIN_PASSWORD_LEN or len(password) > MAX_PASSWORD_LEN or password.lower() == email:
        raise AccountError("weak_password")
    if not hmac.compare_digest(password, confirm or ""):
        raise AccountError("password_mismatch")


def hash_password(password):
    return generate_password_hash(password, method=PASSWORD_HASH_METHOD)


_dummy_hash = None


def _dummy_password_hash():
    """Hash checked when the email is unknown, so timing does not reveal accounts."""
    global _dummy_hash
    if _dummy_hash is None or not _dummy_hash.startswith(PASSWORD_HASH_METHOD):
        _dummy_hash = hash_password(secrets.token_urlsafe(16))
    return _dummy_hash


def generate_key():
    return "egx_" + secrets.token_urlsafe(24)


def hash_key(key):
    return hashlib.sha256(key.encode()).hexdigest()


class SlidingWindowLimiter:
    """In-memory limiter (the app runs a single gunicorn worker)."""

    def __init__(self, limit, window_seconds=3600):
        self.limit = limit
        self.window = window_seconds
        self._hits = {}
        self._lock = threading.Lock()
        self._ops = 0

    def _trim(self, hits, now):
        while hits and now - hits[0] >= self.window:
            hits.popleft()

    def _prune(self, now):
        """Drop buckets with no recent hits so the dict cannot grow forever."""
        for key in list(self._hits):
            hits = self._hits[key]
            self._trim(hits, now)
            if not hits:
                del self._hits[key]

    def is_blocked(self, key, now=None):
        now = time.monotonic() if now is None else now
        with self._lock:
            hits = self._hits.get(key)
            if not hits:
                return False
            self._trim(hits, now)
            return len(hits) >= self.limit

    def hit(self, key, now=None):
        now = time.monotonic() if now is None else now
        with self._lock:
            self._ops += 1
            if self._ops % 1000 == 0:
                self._prune(now)
            hits = self._hits.setdefault(key, deque())
            self._trim(hits, now)
            hits.append(now)

    def allow(self, key, now=None):
        """Record an attempt; False if the limit was already reached."""
        if self.is_blocked(key, now):
            return False
        self.hit(key, now)
        return True

    def info(self, key, now=None):
        """(hits in the window, seconds until the oldest hit expires)."""
        now = time.monotonic() if now is None else now
        with self._lock:
            hits = self._hits.get(key)
            if not hits:
                return 0, 0
            self._trim(hits, now)
            if not hits:
                return 0, 0
            return len(hits), max(1, int(self.window - (now - hits[0]) + 0.999))

    def clear(self):
        with self._lock:
            self._hits.clear()


ip_limiter = SlidingWindowLimiter(SIGNUPS_PER_IP_PER_HOUR)
email_limiter = SlidingWindowLimiter(SIGNUPS_PER_EMAIL_PER_HOUR)
login_ip_limiter = SlidingWindowLimiter(FAILED_LOGINS_PER_IP_PER_HOUR)
login_pair_limiter = SlidingWindowLimiter(FAILED_LOGINS_PER_EMAIL_IP_PER_HOUR)


def _new_key(session, user_id):
    key = generate_key()
    row = ApiKey(user_id=user_id, key_hash=hash_key(key), prefix=key[:8])
    session.add(row)
    session.flush()
    return key, row


def create_account(session, raw_email, password, confirm, client_ip):
    """Create the user and the first API key. Returns (user, raw_key, key_row).

    An existing email is refused; without email verification we cannot tell
    its owner from someone else.
    """
    email = normalize_email(raw_email)
    check_new_password(password, confirm, email)
    if not ip_limiter.allow(client_ip) or not email_limiter.allow(email):
        raise AccountError("rate_limited")
    if session.scalar(select(User).where(User.email == email)):
        raise AccountError("email_exists")
    user = User(email=email, password_hash=hash_password(password))
    session.add(user)
    session.flush()
    key, row = _new_key(session, user.id)
    return user, key, row


def login(session, raw_email, password, client_ip):
    """Return the User for valid credentials, else raise AccountError."""
    email = (raw_email or "").strip().lower()
    pair = f"{email}|{client_ip}"
    if login_ip_limiter.is_blocked(client_ip) or login_pair_limiter.is_blocked(pair):
        raise AccountError("rate_limited")
    user = session.scalar(select(User).where(User.email == email)) if email else None
    stored = user.password_hash if user else _dummy_password_hash()
    ok = check_password_hash(stored, password or "") and user is not None
    if not ok:
        login_ip_limiter.hit(client_ip)
        login_pair_limiter.hit(pair)
        raise AccountError("invalid_credentials")
    return user


def get_user(session, user_id):
    return session.get(User, user_id) if user_id else None


def list_keys(session, user):
    return session.scalars(
        select(ApiKey).where(ApiKey.user_id == user.id).order_by(ApiKey.id)
    ).all()


def create_additional_key(session, user):
    active = [k for k in list_keys(session, user) if k.revoked_at is None]
    if len(active) >= MAX_ACTIVE_KEYS_PER_USER:
        raise AccountError("too_many_keys")
    return _new_key(session, user.id)


def revoke_key(session, user, key_id):
    """Revoke one of the user's own keys (revoking all of them is allowed)."""
    target = session.scalar(
        select(ApiKey).where(ApiKey.id == key_id, ApiKey.user_id == user.id)
    )
    if target is None:
        raise AccountError("not_found")
    if target.revoked_at is None:
        target.revoked_at = utcnow()
    return target


def usage_summary(session, key_rows):
    """{key_id: (requests today, requests this month)} in UTC."""
    ids = [k.id for k in key_rows]
    if not ids:
        return {}
    today = datetime.now(timezone.utc).date()
    month_start = today.replace(day=1)
    rows = session.execute(
        select(ApiKeyUsage.key_id, ApiKeyUsage.day, ApiKeyUsage.requests)
        .where(ApiKeyUsage.key_id.in_(ids), ApiKeyUsage.day >= month_start)
    ).all()
    summary = {i: [0, 0] for i in ids}
    for key_id, day, requests in rows:
        summary[key_id][1] += requests
        if day == today:
            summary[key_id][0] += requests
    return {i: tuple(v) for i, v in summary.items()}
