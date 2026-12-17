"""API key checks, rate limits and usage counting for the price endpoints.

- No `?key=`: the request is anonymous (generous per-IP limit).
- Valid `?key=`: counted for that key and gets a much higher limit.
- Invalid or revoked `?key=`: 401, never silently treated as anonymous.
- Database trouble never breaks the price API: a key that cannot be checked
  falls back to anonymous, and counts that cannot be saved are kept and retried.
"""
import atexit
import re
import threading
import time
from datetime import datetime, timezone

from flask import g, jsonify, request
from sqlalchemy import select

import db
from db import ApiKey, ApiKeyUsage
from keys import SlidingWindowLimiter, hash_key
from signup import client_ip

ANON_REQUESTS_PER_HOUR = 3000       # per client IP; Google Sheets share IPs
KEYED_REQUESTS_PER_HOUR = 20000     # per API key
BAD_KEYS_PER_IP_PER_HOUR = 100      # wrong-key attempts before answering 429
KEY_CACHE_SECONDS = 60
KEY_CACHE_MAX = 20000
USAGE_FLUSH_SECONDS = 300

PRICE_ENDPOINTS = {"get_stock_price", "get_stock_quote", "get_stock_field"}
# Keys are "egx_" + token_urlsafe(24) = 32 URL-safe characters.
KEY_RE = re.compile(r"^egx_[A-Za-z0-9_\-]{32}$")

anon_limiter = SlidingWindowLimiter(ANON_REQUESTS_PER_HOUR)
keyed_limiter = SlidingWindowLimiter(KEYED_REQUESTS_PER_HOUR)
bad_key_limiter = SlidingWindowLimiter(BAD_KEYS_PER_IP_PER_HOUR)


class DbUnavailable(Exception):
    pass


class KeyCache:
    """key hash -> key id (or None for unknown/revoked) for a short time."""

    def __init__(self):
        self._items = {}
        self._lock = threading.Lock()

    def get(self, key_hash):
        with self._lock:
            item = self._items.get(key_hash)
            if item and item[1] > time.monotonic():
                return True, item[0]
            self._items.pop(key_hash, None)
            return False, None

    def set(self, key_hash, key_id):
        with self._lock:
            if len(self._items) >= KEY_CACHE_MAX:
                self._items.clear()
            self._items[key_hash] = (key_id, time.monotonic() + KEY_CACHE_SECONDS)

    def invalidate(self, key_hash):
        with self._lock:
            self._items.pop(key_hash, None)

    def clear(self):
        with self._lock:
            self._items.clear()


key_cache = KeyCache()


def lookup_key_id(raw_key):
    """Id of the active key, None if unknown or revoked. Raises DbUnavailable."""
    key_hash = hash_key(raw_key)
    found, key_id = key_cache.get(key_hash)
    if found:
        return key_id
    if not db.ensure_ready():
        raise DbUnavailable
    try:
        with db.session_scope() as session:
            key_id = session.scalar(
                select(ApiKey.id).where(ApiKey.key_hash == key_hash, ApiKey.revoked_at.is_(None))
            )
    except Exception:
        raise DbUnavailable
    key_cache.set(key_hash, key_id)
    return key_id


class UsageCounter:
    """Counts requests per key per day in memory and saves them in batches.

    Saving happens on the first request after `flush_seconds` (no background
    thread) and when the process exits. Counts that cannot be saved are kept.
    """

    def __init__(self, flush_seconds=USAGE_FLUSH_SECONDS):
        self.flush_seconds = flush_seconds
        self._lock = threading.Lock()
        self._pending = {}
        self._last_used = {}
        self._last_flush = time.monotonic()

    def hit(self, key_id):
        now = datetime.now(timezone.utc)
        with self._lock:
            slot = (key_id, now.date())
            self._pending[slot] = self._pending.get(slot, 0) + 1
            self._last_used[key_id] = now

    def maybe_flush(self):
        with self._lock:
            due = self._pending and time.monotonic() - self._last_flush >= self.flush_seconds
        if due:
            self.flush()

    def flush(self):
        with self._lock:
            batch, used = dict(self._pending), dict(self._last_used)
            self._pending.clear()
            self._last_used.clear()
            self._last_flush = time.monotonic()
        if not batch:
            return
        try:
            if not db.ensure_ready():
                raise DbUnavailable
            with db.session_scope() as session:
                for (key_id, day), n in batch.items():
                    row = session.get(ApiKeyUsage, (key_id, day))
                    if row:
                        row.requests += n
                    else:
                        session.add(ApiKeyUsage(key_id=key_id, day=day, requests=n))
                for key_id, stamp in used.items():
                    key = session.get(ApiKey, key_id)
                    if key:
                        key.last_used_at = stamp
        except Exception:
            with self._lock:  # keep the counts and try again later
                for slot, n in batch.items():
                    self._pending[slot] = self._pending.get(slot, 0) + n
                for key_id, stamp in used.items():
                    self._last_used[key_id] = max(stamp, self._last_used.get(key_id, stamp))

    def clear(self):
        with self._lock:
            self._pending.clear()
            self._last_used.clear()


usage = UsageCounter()
atexit.register(usage.flush)


def _error(status, message, headers=None):
    if request.path.endswith(".json"):
        response = jsonify(error=message)
    else:
        from flask import make_response
        response = make_response(message)
    response.status_code = status
    for name, value in (headers or {}).items():
        response.headers[name] = value
    return response


def check_access():
    """before_request hook for the price endpoints."""
    if request.endpoint not in PRICE_ENDPOINTS:
        return None
    ip = client_ip()
    raw = request.args.get("key")
    key_id = None

    if raw is not None:
        if bad_key_limiter.is_blocked(ip):
            return _error(429, "Too many requests", {"Retry-After": str(bad_key_limiter.info(ip)[1] or 60)})
        valid_shape = bool(KEY_RE.fullmatch(raw))
        try:
            key_id = lookup_key_id(raw) if valid_shape else None
        except DbUnavailable:
            key_id = None
            if valid_shape:          # cannot verify: fail open as anonymous
                raw = None
        if raw is not None and key_id is None:
            bad_key_limiter.hit(ip)
            return _error(401, "Invalid or revoked API key")

    if key_id is not None:
        limiter, bucket, limit = keyed_limiter, f"key:{key_id}", KEYED_REQUESTS_PER_HOUR
    else:
        limiter, bucket, limit = anon_limiter, f"ip:{ip}", ANON_REQUESTS_PER_HOUR
    if not limiter.allow(bucket):
        retry = limiter.info(bucket)[1] or 60
        return _error(429, "Too many requests", {
            "Retry-After": str(retry), "X-RateLimit-Limit": str(limit),
            "X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(retry),
        })
    g.rate = (limiter, bucket, limit)
    if key_id is not None:
        usage.hit(key_id)
        usage.maybe_flush()
    return None


def add_rate_headers(response):
    rate = g.get("rate")
    if rate:
        limiter, bucket, limit = rate
        count, reset = limiter.info(bucket)
        response.headers["X-RateLimit-Limit"] = str(limit)
        response.headers["X-RateLimit-Remaining"] = str(max(0, limit - count))
        response.headers["X-RateLimit-Reset"] = str(reset)
    return response


def init_app(app):
    app.before_request(check_access)
    app.after_request(add_rate_headers)
