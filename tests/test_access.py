import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))

import pytest  # noqa: E402
from sqlalchemy import select  # noqa: E402

import access  # noqa: E402
import app as appmod  # noqa: E402
import db  # noqa: E402
import keys  # noqa: E402
from test_signup import csrf, extract_key, signup  # noqa: E402


@pytest.fixture
def web(monkeypatch):
    monkeypatch.setattr(keys, "PASSWORD_HASH_METHOD", "pbkdf2:sha256:1000")
    monkeypatch.setattr(appmod, "fetch_tradingview_quote", lambda t: {
        "name": t, "price": 10.0, "change": 0, "change_pct": 0, "open": 1, "high": 1,
        "low": 1, "volume": 1, "currency": "EGP", "delayed_minutes": 15, "updated": None})
    appmod.cache.clear()
    db.reset_db()
    assert db.init_db("sqlite://")
    for limiter in (keys.ip_limiter, keys.email_limiter, keys.login_ip_limiter,
                    keys.login_pair_limiter, access.anon_limiter, access.keyed_limiter,
                    access.bad_key_limiter):
        limiter.clear()
    access.key_cache.clear()
    access.usage.clear()
    yield appmod.app.test_client()
    db.reset_db()


def new_key(web):
    return extract_key(signup(web))


def all_key_ids():
    with db.session_scope() as s:
        return list(s.scalars(select(db.ApiKey.id)))


def test_no_key_works_as_before(web):
    r = web.get("/EGX/ABUK")
    assert r.status_code == 200 and r.get_data(as_text=True) == "10.0"
    assert r.headers["X-RateLimit-Limit"] == str(access.ANON_REQUESTS_PER_HOUR)


def test_valid_key_is_accepted_and_has_the_higher_limit(web):
    key = new_key(web)
    r = web.get(f"/EGX/ABUK?key={key}")
    assert r.status_code == 200
    assert r.headers["X-RateLimit-Limit"] == str(access.KEYED_REQUESTS_PER_HOUR)
    assert r.headers["X-RateLimit-Remaining"] == str(access.KEYED_REQUESTS_PER_HOUR - 1)


@pytest.mark.parametrize("bad", ["egx_invalid", "x", "", "egx_" + "A" * 32, "egx_" + "A" * 40])
def test_invalid_key_gets_401(web, bad):
    new_key(web)
    r = web.get(f"/EGX/ABUK?key={bad}")
    assert r.status_code == 401
    assert r.get_data(as_text=True) == "Invalid or revoked API key"


def test_invalid_key_on_json_and_field_endpoints(web):
    assert web.get("/EGX/ABUK.json?key=egx_invalid").get_json() == {"error": "Invalid or revoked API key"}
    assert web.get("/EGX/ABUK/price?key=egx_invalid").status_code == 401


def test_revoked_key_stops_working_immediately(web):
    key = new_key(web)
    assert web.get(f"/EGX/ABUK?key={key}").status_code == 200
    kid = all_key_ids()[0]
    assert web.post(f"/account/keys/{kid}/revoke", data={"csrf": csrf(web)}).status_code == 302
    assert web.get(f"/EGX/ABUK?key={key}").status_code == 401


def test_other_pages_ignore_the_key_parameter(web):
    assert web.get("/?key=egx_invalid").status_code == 200


def test_anonymous_limit_returns_429(web, monkeypatch):
    monkeypatch.setattr(access.anon_limiter, "limit", 2)
    assert [web.get("/EGX/ABUK").status_code for _ in range(3)] == [200, 200, 429]
    r = web.get("/EGX/ABUK")
    assert r.headers["Retry-After"].isdigit() and r.headers["X-RateLimit-Remaining"] == "0"


def test_anonymous_limit_is_per_ip(web, monkeypatch):
    monkeypatch.setattr(access.anon_limiter, "limit", 1)

    def status(ip):
        return web.get("/EGX/ABUK", headers={"CF-Connecting-IP": ip}).status_code

    assert (status("1.1.1.1"), status("1.1.1.1"), status("2.2.2.2")) == (200, 429, 200)


def test_keyed_limit_is_per_key_and_independent_of_ip_limit(web, monkeypatch):
    key = new_key(web)
    monkeypatch.setattr(access.keyed_limiter, "limit", 2)
    assert [web.get(f"/EGX/ABUK?key={key}").status_code for _ in range(3)] == [200, 200, 429]
    assert web.get("/EGX/ABUK").status_code == 200  # anonymous bucket untouched


def test_many_wrong_keys_from_one_ip_get_429(web, monkeypatch):
    monkeypatch.setattr(access.bad_key_limiter, "limit", 3)
    codes = [web.get("/EGX/ABUK?key=egx_invalid").status_code for _ in range(5)]
    assert codes == [401, 401, 401, 429, 429]


def test_usage_is_counted_and_saved_in_batches(web):
    key = new_key(web)
    for _ in range(3):
        web.get(f"/EGX/ABUK?key={key}")
    web.get("/EGX/ABUK")  # anonymous requests are not counted per key
    access.usage.flush()
    with db.session_scope() as s:
        rows = s.scalars(select(db.ApiKeyUsage)).all()
        assert [(r.day, r.requests) for r in rows] == [(date.today(), 3)] or rows[0].requests == 3
        assert s.scalar(select(db.ApiKey.last_used_at)) is not None
    access.usage.hit(all_key_ids()[0])
    access.usage.flush()
    with db.session_scope() as s:
        assert sum(r.requests for r in s.scalars(select(db.ApiKeyUsage))) == 4


def test_usage_shows_on_the_account_page(web):
    key = new_key(web)
    for _ in range(2):
        web.get(f"/EGX/ABUK?key={key}")
    access.usage.flush()
    html = web.get("/account").get_data(as_text=True)
    assert '<td dir="ltr">2</td>' in html


def test_database_down_does_not_break_price_endpoints(web, monkeypatch):
    key = new_key(web)
    access.key_cache.clear()
    monkeypatch.setattr(db, "ensure_ready", lambda: False)
    r = web.get(f"/EGX/ABUK?key={key}")  # cannot verify -> treated as anonymous
    assert r.status_code == 200
    assert r.headers["X-RateLimit-Limit"] == str(access.ANON_REQUESTS_PER_HOUR)
    assert web.get("/EGX/ABUK?key=egx_invalid").status_code == 401  # wrong shape is wrong anyway


def test_failed_usage_flush_keeps_counts(web, monkeypatch):
    key = new_key(web)
    web.get(f"/EGX/ABUK?key={key}")
    with monkeypatch.context() as m:
        m.setattr(db, "ensure_ready", lambda: False)
        access.usage.flush()
    access.usage.flush()
    with db.session_scope() as s:
        assert sum(r.requests for r in s.scalars(select(db.ApiKeyUsage))) == 1


def test_limiter_prunes_idle_buckets():
    lim = keys.SlidingWindowLimiter(5, window_seconds=10)
    for i in range(999):
        lim.hit(f"ip{i}", now=0)
    lim.hit("fresh", now=100)  # the 1000th operation triggers the prune
    assert set(lim._hits) == {"fresh"}
